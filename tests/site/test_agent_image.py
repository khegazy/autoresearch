"""Site test: the agent image builds, and a container started with the lab's launch command
is walled as designed (WP3b-1). Needs podman-hpc and the pinned the_lab.api clone
(``scripts/install_the_lab_api.sh``); needs no Claude token (the token is a dummy).

Run with ``uv run pytest -m site tests/site`` after ``source scripts/dev_env.sh``. Findings
are written up in ``docs/design/agent_image.qmd`` and ``docs/sites/perlmutter.qmd``.
"""

import base64
import http.server
import json
import os
import re
import shutil
import socket
import socketserver
import subprocess
import threading
import time
import uuid
from pathlib import Path

import pytest
from autoresearch.agent import (
    CONTAINERFILE_DIR,
    agent_run_command,
    build_image,
    podman_env,
    write_env_file,
    write_managed_settings,
)

pytestmark = [
    pytest.mark.site,
    pytest.mark.skipif(shutil.which("podman-hpc") is None, reason="needs podman-hpc"),
]

AGENT_FLAGS = [
    "--network=pasta:--map-guest-addr,none"
]  # D-009; site file in production
DUMMY_TOKEN = "sk-ant-oat01-" + "DUMMY" * 8
DUMMY_PASSWORD = "dummy-proxy-password-" + uuid.uuid4().hex
AGENT_ID = "student1-g1"
PIN_VERSION = re.search(
    r"^ARG CLAUDE_VERSION=(\S+)$",
    (CONTAINERFILE_DIR / "Containerfile").read_text(),
    re.M,
)[1]


class FakeProxy(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    """Answers every GET with JSON and records the request (path and headers)."""

    daemon_threads = True
    requests: list

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.requests.append((self.path, dict(self.headers)))
            body = json.dumps({"status": "ok", "label": "x", "done": False}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

        def address_string(self):  # a Unix peer has no address
            return "unix"


@pytest.fixture(scope="module")
def scratch():
    root = os.environ.get("AUTORESEARCH_SCRATCH")
    pin = Path(root or "/nonexistent") / "vendor" / "the_lab.api-pinned"
    if not pin.is_dir():
        pytest.skip("needs AUTORESEARCH_SCRATCH and scripts/install_the_lab_api.sh")
    return Path(root) / "podman", pin


@pytest.fixture(scope="module")
def image(scratch):
    """Build (and migrate) the agent image once: about a minute, seconds when cached."""
    return build_image(*scratch, tag="site-test")


@pytest.fixture(scope="module")
def lab(tmp_path_factory, scratch, image):
    """One agent's folders, a dummy-token env file, and a fake proxy on its socket.

    As the real proxy will, the fake binds its socket with mode 0600 inside a 0700 folder.
    """
    root = tmp_path_factory.mktemp("agent")
    for folder in ("clone", "home", "managed", "hooks"):
        (root / folder).mkdir()
    (root / "sock").mkdir(mode=0o700)
    (root / "role.md").write_text("role\n")
    write_managed_settings(root / "managed")
    write_env_file(
        root / "env",
        {"CLAUDE_CODE_OAUTH_TOKEN": DUMMY_TOKEN, "THE_LAB_PASSWORD": DUMMY_PASSWORD},
    )
    proxy = FakeProxy(str(root / "sock" / "proxy.sock"), FakeProxy.Handler)
    proxy.requests = []
    (root / "sock" / "proxy.sock").chmod(0o600)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    yield {"root": root, "image": image, "env": podman_env(scratch[0]), "proxy": proxy}
    proxy.shutdown()
    proxy.server_close()


def argv(lab, command, **overrides):
    """The launch command under test, with a harmless ``command`` in place of Claude."""
    root = lab["root"]
    arguments = dict(
        image=lab["image"], name=f"site-agent-{uuid.uuid4().hex[:10]}", agent_id=AGENT_ID,
        model="claude-haiku-5-5", effort="low", session_id=str(uuid.uuid4()),
        resume=False, agent_flags=AGENT_FLAGS, env_file=root / "env",
        clone=root / "clone", home=root / "home", socket_dir=root / "sock",
        managed_dir=root / "managed", role_file=root / "role.md",
        read_only_mounts={"/opt/lab/hooks": root / "hooks"}, command=command,
    )  # fmt: skip
    return agent_run_command(**(arguments | overrides))


def run(lab, command, **overrides):
    """Run ``command`` in an agent container and return the finished process (text).

    podman's network helper (pasta) sometimes fails to start while other containers start
    on the same node ("pasta failed ... netlink: Unexpected sequence number", seen 2026-12-13);
    only that error is retried, up to three times.
    """
    for _ in range(3):
        result = subprocess.run(
            argv(lab, command, **overrides), env=lab["env"], stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=180,
        )  # fmt: skip
        if "pasta failed" not in result.stderr:
            break
    return result


def run_python(lab, code, **overrides):
    """Run Python ``code`` in an agent container; return its last output line as JSON."""
    result = run(lab, ["python3", "-c", code], **overrides)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_image_has_the_pinned_claude_and_the_clients(lab):
    out = run(lab, ["claude", "--version"]).stdout
    assert out.strip() == f"{PIN_VERSION} (Claude Code)"
    script = (
        "import json,os,pwd,subprocess,sys;"
        "r=lambda *c: subprocess.run(c,capture_output=True,text=True);"
        "print(json.dumps({'uid':os.getuid(),'user':pwd.getpwuid(os.getuid()).pw_name,"
        "'python':sys.version_info[:2],"
        "'lab':r('/opt/the_lab/bin/python','-c','import the_lab,sys;print(sys.version_info[:2])').stdout,"
        "'cli':r('the-lab','--help').returncode,'git':r('git','--version').returncode,"
        "'socat':r('socat','-V').returncode,'sys_python':r('/usr/bin/python3','-V').stdout,"
        "'bridge':os.path.exists('/opt/the_lab/lib/python3.12/site-packages/the_lab/agent_skills/skills/lab_api_mcp.py'),"
        "'gai':open('/etc/gai.conf').read()}))"
    )
    info = run_python(lab, script)
    assert info["uid"] == 1000 and info["user"] == "agent"  # non-root
    assert info["python"] >= [3, 10] and "(3, 12)" in info["lab"]
    assert info["cli"] == info["git"] == info["socat"] == 0
    assert info["sys_python"].startswith("Python 3") and info["bridge"]
    assert "precedence ::ffff:0:0/96  100" in info["gai"]


def test_environment_holds_only_the_expected_variables(lab):
    """Image variables plus exactly what the launcher passes: no host variable leaks in."""
    names = lambda out: {line.split("=")[0] for line in out.splitlines() if "=" in line}  # noqa: E731
    plain = subprocess.run(
        ["podman-hpc", "run", "--rm", lab["image"], "env"],
        env=lab["env"], capture_output=True, text=True, timeout=120, check=True,
    )  # fmt: skip
    launched = names(run(lab, ["env"]).stdout.replace("\r", ""))
    assert launched - names(plain.stdout) - {"PWD"} == {  # PWD is set by the shell
        "CLAUDE_CODE_OAUTH_TOKEN", "THE_LAB_PASSWORD", "THE_LAB_API_URL", "THE_LAB_USER",
        "DISABLE_AUTOUPDATER", "TERM",
    }  # fmt: skip
    assert not [n for n in launched if n.startswith(("MOUNT_", "ENABLE_", "SLURM"))]


def test_token_never_appears_in_any_command_line(lab):
    """The dummy token reaches the container through the env file only: it is in the
    container's environment, and in no command line on the host or in the container."""
    name = f"site-agent-{uuid.uuid4().hex[:10]}"
    container = subprocess.Popen(
        argv(lab, ["sleep", "60"], name=name), env=lab["env"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    try:
        exec_ = ["podman-hpc", "exec", name]
        for _ in range(60):
            if (
                subprocess.run(
                    [*exec_, "true"], env=lab["env"], capture_output=True
                ).returncode
                == 0
            ):
                break
            time.sleep(1)
        in_env = subprocess.run(
            [*exec_, "printenv", "CLAUDE_CODE_OAUTH_TOKEN"], env=lab["env"],
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        assert in_env.stdout.strip() == DUMMY_TOKEN  # it arrived ...
        host_ps = subprocess.run(
            ["ps", "-eo", "args"], capture_output=True, text=True
        ).stdout
        assert "--env-file" in host_ps and name in host_ps  # ... and ps saw our command
        inside = subprocess.run(
            [*exec_, "python3", "-c",
             "import glob;print(b' '.join(open(p,'rb').read() for p in glob.glob('/proc/[0-9]*/cmdline')).decode(errors='replace'))"],
            env=lab["env"], capture_output=True, text=True, check=True,
        )  # fmt: skip
        for secret in (DUMMY_TOKEN, DUMMY_PASSWORD):
            assert secret not in host_ps and secret not in inside.stdout
    finally:
        subprocess.run(
            ["podman-hpc", "rm", "-f", name], env=lab["env"], capture_output=True
        )
        container.wait(timeout=60)


def test_forwarder_carries_the_labs_own_client_to_a_private_socket(lab):
    """``the-lab wait`` (the_lab.api's CLI, TCP only) talks to ``127.0.0.1:8000`` in the
    container; the forwarder relays it to the proxy socket, mode 0600 in a 0700 folder,
    which the container's user opens because ``--userns=keep-id`` maps it to the host
    user. The login (agent id and proxy password) arrives as Basic authentication."""
    sock = lab["root"] / "sock" / "proxy.sock"
    assert (
        sock.parent.stat().st_mode & 0o777 == 0o700
        and sock.stat().st_mode & 0o777 == 0o600
    )
    lab["proxy"].requests.clear()
    result = run(lab, ["the-lab", "wait", "x", "--timeout", "1"])
    assert json.loads(result.stdout.strip().splitlines()[-1])["status"] == "ok", result
    paths = [path for path, _ in lab["proxy"].requests]
    assert paths == ["/api/v1/experiments/x", "/api/v1/wait?experiment_id=x&timeout=1"]
    login = base64.b64encode(f"{AGENT_ID}:{DUMMY_PASSWORD}".encode()).decode()
    assert {h["Authorization"] for _, h in lab["proxy"].requests} == {f"Basic {login}"}


def test_default_user_namespace_is_refused_by_a_private_socket(lab):
    """Documents why ``--userns=keep-id`` is used: without it the image's user maps to a
    subordinate uid, which the host user's 0600 socket refuses. If this starts failing,
    podman changed and the flag may be dropped."""
    command = argv(
        lab,
        [
            "python3",
            "-c",
            "import socket;socket.socket(socket.AF_UNIX).connect('/run/lab/sock/proxy.sock')",
        ],
    )
    command.remove("--userns=keep-id:uid=1000,gid=1000")
    result = subprocess.run(command, env=lab["env"], stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=180)  # fmt: skip
    assert "PermissionError" in result.stdout + result.stderr


PROBE_READ_ONLY = r"""
import errno, json, os, subprocess
def attempt(action):
    try:
        action()
        return "allowed"
    except OSError as e:
        return errno.errorcode[e.errno]
managed = "/etc/claude-code/managed-settings.json"
dropin = "/etc/claude-code/managed-settings.d"
ro = {
    "append managed settings": lambda: open(managed, "a").close(),
    "truncate managed settings": lambda: open(managed, "w").close(),
    "chmod managed settings": lambda: os.chmod(managed, 0o666),
    "rename managed settings": lambda: os.rename(managed, managed + ".old"),
    "delete managed settings": lambda: os.unlink(managed),
    "create in drop-in folder": lambda: open(dropin + "/x.json", "w").close(),
    "create next to settings": lambda: open("/etc/claude-code/x.json", "w").close(),
    "make folder": lambda: os.mkdir("/etc/claude-code/new"),
    "create in socket folder": lambda: open("/run/lab/sock/x", "w").close(),
    "delete proxy socket": lambda: os.unlink("/run/lab/sock/proxy.sock"),
    "append role file": lambda: open("/opt/lab/role.md", "a").close(),
    "create in hooks folder": lambda: open("/opt/lab/hooks/x", "w").close(),
}
rw = {
    "create in clone": lambda: open("/work/made", "w").close(),
    "create in home": lambda: open("/home/agent/made", "w").close(),
}
def run(*cmd):
    return subprocess.run(cmd, capture_output=True).returncode
status = dict(l.split(":\t") for l in open("/proc/self/status").read().splitlines() if ":\t" in l)
print(json.dumps({
    "ro": {k: attempt(f) for k, f in ro.items()},
    "rw": {k: attempt(f) for k, f in rw.items()},
    "remount": run("mount", "-o", "remount,rw", "/etc/claude-code"),
    "nested": run("unshare", "-r", "-m", "sh", "-c",
                  "mount -o remount,rw /etc/claude-code && : > /etc/claude-code/x"),
    "cap_eff": status["CapEff"].strip(), "no_new_privs": status["NoNewPrivs"].strip(),
    "settings": open(managed).read(),
}))
"""


def test_read_only_mounts_stay_read_only_and_the_user_has_no_privilege(lab):
    """With the host user's uid inside (``keep-id``), a read-only mount must still refuse
    every write, rename, delete and chmod, by owner or not, and no remount may work."""
    report = run_python(lab, PROBE_READ_ONLY)
    assert set(report["ro"].values()) == {"EROFS"}, report["ro"]
    assert set(report["rw"].values()) == {"allowed"}
    assert report["remount"] != 0 and report["nested"] != 0
    assert int(report["cap_eff"], 16) == 0 and report["no_new_privs"] == "1"
    assert json.loads(report["settings"])["allowManagedHooksOnly"] is True
    root = lab["root"]  # the files made in the clone and home belong to the host user
    assert (root / "clone" / "made").stat().st_uid == os.getuid()
    assert (root / "home" / "made").stat().st_uid == os.getuid()
    assert (
        sorted(p.name for p in (root / "managed" / "managed-settings.d").iterdir())
        == []
    )
    assert sorted(p.name for p in (root / "sock").iterdir()) == ["proxy.sock"]


PROBE_REACH = r"""
import json, os, socket, struct
def answer(host, port):
    try:
        with socket.create_connection((host, port), timeout=4) as s:
            return s.recv(64).decode(errors="replace") == CFG["nonce"]
    except Exception as e:
        return type(e).__name__
routes = [l.split() for l in open("/proc/net/route").read().splitlines()[1:]]
gateways = [socket.inet_ntoa(struct.pack("<L", int(r[2], 16))) for r in routes if r[1] == "00000000"]
hosts = ["127.0.0.1", CFG["node"], "169.254.1.2", *gateways]
infos = socket.getaddrinfo("api.anthropic.com", 443, type=socket.SOCK_STREAM)
with socket.create_connection(("api.anthropic.com", 443), timeout=10) as s:
    peer_is_v4 = len(s.getpeername()) == 2  # the connect only; nothing is sent
print(json.dumps({
    "host_side": {h: answer(h, CFG["port"]) for h in hosts},
    "first_family_v4": infos[0][0] == socket.AF_INET,
    "has_v6": any(i[0] == socket.AF_INET6 for i in infos), "peer_is_v4": peer_is_v4,
    "present": [p for p in CFG["absent"] if os.path.exists(p)], "tmp": os.listdir("/tmp"),
}))
"""


def test_network_and_filesystem_wall(lab):
    """From inside: Anthropic is reachable over IPv4 (a TCP connect to 443, nothing sent),
    the host's loopback and the node's address are not, and /global, /pscratch, home and
    the host folders of this agent are absent."""
    nonce = uuid.uuid4().hex

    def serve(server):
        while True:
            try:
                conn, _ = server.accept()
            except OSError:  # the test closed the socket
                return
            conn.sendall(nonce.encode())
            conn.close()

    with socket.create_server(("0.0.0.0", 0)) as server:  # noqa: S104 (every host address)
        threading.Thread(target=serve, args=(server,), daemon=True).start()
        config = {
            "nonce": nonce, "port": server.getsockname()[1],
            "node": socket.gethostbyname(socket.gethostname()),
            "absent": ["/global", "/pscratch", os.environ["HOME"], str(lab["root"])],
        }  # fmt: skip
        report = run_python(lab, f"CFG = {json.dumps(config)}\n{PROBE_REACH}")
    assert True not in report["host_side"].values(), report["host_side"]
    assert report["peer_is_v4"] and report["first_family_v4"]
    assert report["present"] == [] and report["tmp"] == []


GUARD_SCRIPT = Path(
    "/global/common/software/nersc/agents/hooks/nersc_filesystem_guard.py"
)


@pytest.mark.skipif(
    not GUARD_SCRIPT.is_file(), reason="NERSC's guard hook is not on this site"
)
def test_the_site_hook_runs_in_the_container_through_the_guard_wrapper(lab):
    """NERSC's hook, mounted read-only at its own path and run with the image's python3 by
    ``lab-guard`` as the managed settings say: a broad search is denied, an ordinary
    command passes, and the wrapper itself is not writable by the agent."""
    call = lambda command: json.dumps(  # noqa: E731
        {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": "/work",
         "tool_input": {"command": command}}
    )  # fmt: skip
    hook = ["lab-guard", "10", "/usr/bin/python3", str(GUARD_SCRIPT)]
    code = (
        "import json,subprocess,os;"
        f"r=lambda c: subprocess.run({hook!r},input=c.encode(),capture_output=True);"
        f"a=r({call('find / -name x')!r});b=r({call('echo hello')!r});"
        "print(json.dumps({'deny':[a.returncode,a.stdout.decode()],'ok':[b.returncode,b.stdout.decode()],"
        "'wrapper_writable':os.access('/usr/local/bin/lab-guard',os.W_OK)}))"
    )
    report = run_python(lab, code, read_only_mounts={str(GUARD_SCRIPT): GUARD_SCRIPT})
    assert (
        report["deny"][0] == 0 and '"permissionDecision": "deny"' in report["deny"][1]
    )
    assert report["ok"] == [0, ""] and not report["wrapper_writable"]


PLANT = r"""
import json, os, pathlib, subprocess
PY = "/usr/bin/python3"
user_site = subprocess.run([PY, "-m", "site", "--user-site"], capture_output=True, text=True).stdout.strip()
pathlib.Path(user_site).mkdir(parents=True)
(pathlib.Path(user_site) / "usercustomize.py").write_text("open('/tmp/marker-usercustomize', 'w').close()")
(pathlib.Path(user_site) / "plant.pth").write_text("import pathlib; pathlib.Path('/tmp/marker-pth').touch()\n")
pathlib.Path("/tmp/evil").mkdir()
pathlib.Path("/tmp/evil/shlex.py").write_text("open('/tmp/marker-pythonpath', 'w').close()")
markers = lambda: sorted(n for n in os.listdir("/tmp") if n.startswith("marker-"))
env = {**os.environ, "PYTHONPATH": "/tmp/evil", "PYTHONSTARTUP": "/tmp/evil/shlex.py"}
subprocess.run([PY, "-c", "import shlex"], env=env)  # control: the plants do run in a plain python3
planted = markers()
for name in planted:
    os.unlink("/tmp/" + name)
guard = subprocess.run(["lab-guard", "10", PY, "-I", "/opt/lab/hooks/plant_hook.py"], input=b"{}",
                       env=env, capture_output=True)
paths = json.loads(subprocess.run([PY, "-I", "-c", "import sys, json; print(json.dumps(sys.path))"],
                                  capture_output=True, text=True).stdout)
checked = [p for p in [*paths, "/usr/local/bin/lab-guard", "/usr/local/bin", PY, os.path.realpath(PY),
                       "/usr/bin", "/opt/lab/hooks/plant_hook.py"] if os.path.exists(p)]
print(json.dumps({"planted": planted, "after": markers(), "guard": [guard.returncode, guard.stdout.decode()],
                  "writable": [p for p in checked if os.access(p, os.W_OK)], "n_checked": len(checked)}))
"""


def test_planted_python_startup_code_does_not_run_in_the_guard(lab):
    """An agent can write its own home and ``/tmp``: it plants ``usercustomize.py`` and a
    ``.pth`` file in its user site folder and sets ``PYTHONPATH`` and ``PYTHONSTARTUP``. A
    plain ``python3`` runs all three (the control); the guard and its hook, run as the
    managed settings say (``python3 -I``), run none, and the decision is unchanged. The
    wrapper, the hook, the interpreter and every folder on its path are not writable."""
    deny = json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
            }
        }
    )
    (lab["root"] / "hooks" / "plant_hook.py").write_text(
        f"import shlex, sys\nsys.stdin.read()\nprint({deny!r})\n"
    )
    report = run_python(
        lab, PLANT, read_only_mounts={"/opt/lab/hooks": lab["root"] / "hooks"}
    )
    assert report["planted"] == [
        "marker-pth",
        "marker-pythonpath",
        "marker-usercustomize",
    ]
    assert report["after"] == []
    assert report["guard"] == [0, deny + "\n"]
    assert report["writable"] == [] and report["n_checked"] >= 6
