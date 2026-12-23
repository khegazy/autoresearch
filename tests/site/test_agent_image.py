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
    write_env_file,
    write_managed_settings,
)
from autoresearch.trial import podman_env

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
    posts: list  # (path, JSON body) of every POST

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.requests.append((self.path, dict(self.headers)))
            answer = {"ok": True, "tools": [{"name": "lab_state", "description": "View.", "input_schema": {"type": "object", "properties": {}}}]} if self.path == "/lab/v1/tools" else {"status": "ok", "label": "x", "done": False}  # fmt: skip
            if self.path.startswith("/api/v1/wait") and getattr(self.server, "release", None):  # fmt: skip
                self.server.release.wait()  # S2: the long poll of ``the-lab wait`` is held until the test releases it
                answer = {"experiment": {"status": "completed", "label": "x"}}
            body = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.server.requests.append((self.path, dict(self.headers)))
            self.server.posts.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))  # fmt: skip
            body = json.dumps({"ok": True, "state": "pelican"}).encode()
            self.send_response(200)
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


def agent_root(root, password):
    """Fill the folder ``root`` with one agent's mounts (clone, home, managed settings, hooks, a 0700 socket folder, role) and a dummy-token env file holding ``password``; return ``root``."""
    for folder in ("clone", "home", "managed", "hooks"):
        (root / folder).mkdir()
    (root / "sock").mkdir(mode=0o700)
    (root / "role.md").write_text("role\n")
    write_managed_settings(root / "managed")
    write_env_file(
        root / "env",
        {"CLAUDE_CODE_OAUTH_TOKEN": DUMMY_TOKEN, "THE_LAB_PASSWORD": password},
    )
    return root


@pytest.fixture(scope="module")
def lab(tmp_path_factory, scratch, image):
    """One agent's folders, a dummy-token env file, and a fake proxy on its socket.

    As the real proxy will, the fake binds its socket with mode 0600 inside a 0700 folder.
    """
    root = agent_root(tmp_path_factory.mktemp("agent"), DUMMY_PASSWORD)
    proxy = FakeProxy(str(root / "sock" / "proxy.sock"), FakeProxy.Handler)
    proxy.requests, proxy.posts = [], []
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


@pytest.mark.selfcheck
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
        "DISABLE_AUTOUPDATER", "MCP_TIMEOUT", "TERM",
    }  # fmt: skip
    assert not [n for n in launched if n.startswith(("MOUNT_", "ENABLE_", "SLURM"))]


@pytest.mark.selfcheck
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


def test_the_lab_tool_server_lists_and_calls_through_the_forwarder_with_the_agents_login(
    lab,
):
    """``hooks/lab_mcp`` (mounted read-only like the hooks, so the image needs no rebuild) runs on the image's own
    ``/usr/bin/python3 -I``: its ``tools/list`` is the proxy's ``GET /lab/v1/tools``, its ``tools/call`` a ``POST`` with the
    arguments as the body whose answer comes back unchanged, and the password is in no command line. (A refusal
    passes through as an ordinary result: ``tests/test_lab_mcp.py``.)"""
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "lab_state", "arguments": {"a": 1}}},
    ]  # fmt: skip
    lines = "".join(json.dumps(m) + "\n" for m in messages)
    lab["proxy"].requests.clear()
    lab["proxy"].posts.clear()
    result = run(lab, ["sh", "-c", f"printf '%s' '{lines}' | /usr/bin/python3 -I /opt/lab/hooks/lab_mcp"], read_only_mounts={"/opt/lab/hooks": Path(__file__).parents[2] / "hooks"})  # fmt: skip
    assert result.returncode == 0, result
    replies = [
        json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")
    ]
    assert [r["id"] for r in replies] == [1, 2, 3] and replies[0]["result"][
        "protocolVersion"
    ] == "2025-06-18"
    assert [t["name"] for t in replies[1]["result"]["tools"]] == ["lab_state"]
    assert json.loads(replies[2]["result"]["content"][0]["text"]) == {"ok": True, "state": "pelican"} and "isError" not in replies[2]["result"]  # fmt: skip
    assert lab["proxy"].posts == [("/lab/v1/tools/lab_state", {"a": 1})]
    login = base64.b64encode(f"{AGENT_ID}:{DUMMY_PASSWORD}".encode()).decode()
    assert {h["Authorization"] for _, h in lab["proxy"].requests} == {f"Basic {login}"}
    assert (
        DUMMY_PASSWORD
        not in subprocess.run(
            ["ps", "-eo", "args"], capture_output=True, text=True
        ).stdout
    )


@pytest.mark.selfcheck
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
    "cap_bnd": status["CapBnd"].strip(),
    "settings": open(managed).read(),
}))
"""


@pytest.mark.selfcheck
def test_read_only_mounts_stay_read_only_and_the_user_has_no_privilege(lab):
    """With the host user's uid inside (``keep-id``), a read-only mount must still refuse
    every write, rename, delete and chmod, by owner or not, and no remount may work."""
    report = run_python(lab, PROBE_READ_ONLY)
    assert set(report["ro"].values()) == {"EROFS"}, report["ro"]
    assert set(report["rw"].values()) == {"allowed"}
    assert report["remount"] != 0 and report["nested"] != 0
    assert int(report["cap_eff"], 16) == 0 and report["no_new_privs"] == "1"
    # A non-root user has CapEff 0 without --cap-drop=all too (review: this passed with the
    # flag removed); the bounding set is what the flag changes.
    assert int(report["cap_bnd"], 16) == 0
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


@pytest.mark.selfcheck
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


@pytest.mark.selfcheck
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


# --- Adversarial tests added by the WP3b-1 review (docs/notes/research/2026-12-13_review_wp3b1.md)

PROBE_LIMITS = r"""
import errno, json, os
def attempt(path):
    try:
        open(path, "w").close()
        return "allowed"
    except OSError as e:
        return errno.errorcode[e.errno]
status = dict(l.split(":\t") for l in open("/proc/self/status").read().splitlines() if ":\t" in l)
st = os.statvfs("/tmp")
def cgroup(name):
    try:
        return open("/sys/fs/cgroup/" + name).read().strip()
    except OSError:
        return None
def mknod():
    try:
        os.mknod("/work/dev", 0o600 | 0o020000, os.makedev(1, 3))
        return "allowed"
    except OSError as e:
        return errno.errorcode[e.errno]
def hardlink():
    open("/work/src", "w").close()
    try:
        os.link("/work/src", "/home/agent/linked")
        return "allowed"
    except OSError as e:
        return errno.errorcode[e.errno]
print(json.dumps({
    "seccomp": status["Seccomp"].strip(),
    "writes": {p: attempt(p) for p in ("/x", "/var/tmp/x", "/usr/local/bin/x", "/etc/x",
                                       "/proc/self/root/etc/x", "/proc/1/root/var/tmp/x",
                                       "/run/x", "/tmp/x", "/dev/shm/x")},
    "tmp_bytes": st.f_blocks * st.f_frsize,
    "memory_max": cgroup("memory.max"), "pids_max": cgroup("pids.max"),
    "mknod": mknod(), "hardlink": hardlink(),
}))
"""


@pytest.mark.selfcheck
def test_the_container_is_bounded_and_its_image_read_only(lab):
    """Review finding H1-H3: podman-hpc turns seccomp off by default; the image's own
    layer was writable (and sits on the node-local disk every user's containers share);
    memory and processes were unlimited, while the agent shares the owner's account and
    so the lab manager's process count. Every one failed before the review's fix."""
    report = run_python(lab, PROBE_LIMITS)
    assert report["seccomp"] == "2", report  # 2 = filter mode
    writes = report["writes"]
    assert writes.pop("/tmp/x") == writes.pop("/dev/shm/x") == "allowed"
    assert set(writes.values()) == {"EROFS"}, writes
    assert 0 < report["tmp_bytes"] <= 2**30
    assert report["memory_max"] == str(4 * 2**30) and report["pids_max"] == "512"
    assert report["mknod"] == "EPERM"  # no device node in a folder the lab later reads
    assert report["hardlink"] == "EXDEV"  # clone and home are separate mounts


@pytest.mark.selfcheck
def test_a_mount_variable_in_the_containers_environment_mounts_nothing(lab, scratch):
    """Review finding M1: podman-hpc's prestart hook reads the *container's* environment
    (``hook_tool.py``) and bind-mounts host folders for ``MOUNT_HOME`` and friends; with
    ``keep-id`` that would have given the agent the lab's image store. The launcher turns
    the hook off. The variable is added here by hand, as an env-file line would add it."""
    command = argv(
        lab, ["sh", "-c", "grep -c ' /pscratch\\| /global' /proc/self/mountinfo"]
    )
    at = command.index("--env-file")
    command[at:at] = [
        "-e",
        "MOUNT_HOME=1",
        "-e",
        "MOUNT_SCRATCH=1",
        "-e",
        "MOUNT_CFS=1",
    ]
    result = subprocess.run(command, env=lab["env"], stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=180)  # fmt: skip
    assert result.stdout.strip().splitlines()[-1] == "0", result.stdout + result.stderr


SHOW_NEIGHBOURS = r"""
import json, os, socket
def fetch():
    try:
        with socket.create_connection(("127.0.0.1", 8000), timeout=5) as s:
            s.sendall(b"GET /x HTTP/1.0\r\n\r\n")
            return s.recv(4096).decode(errors="replace").rsplit("\n", 1)[-1]
    except Exception as e:
        return type(e).__name__
open("/dev/shm/mine-" + os.environ["THE_LAB_PASSWORD"][-6:], "w").close()
print(json.dumps({
    "ns": {n: os.readlink("/proc/self/ns/" + n) for n in ("pid", "net", "ipc", "mnt", "uts", "user")},
    "pids": sorted(int(p) for p in os.listdir("/proc") if p.isdigit()),
    "environs": sorted({v.split(b"=", 1)[1].decode() for p in os.listdir("/proc")
                        if p.isdigit() and os.access(f"/proc/{p}/environ", os.R_OK)
                        for v in open(f"/proc/{p}/environ", "rb").read().split(b"\0")
                        if v.startswith(b"THE_LAB_PASSWORD=")}),
    "shm": sorted(os.listdir("/dev/shm")), "tmp": sorted(os.listdir("/tmp")),
    "forwarder": fetch(),
}))
"""


@pytest.mark.selfcheck
def test_two_agents_share_nothing_but_the_host_user(lab, tmp_path):
    """S19 between agents: both containers map to the same host uid (``keep-id``), so only
    namespaces separate them. Agent B runs while A looks: A's namespaces, process list,
    shared memory, /tmp and forwarder are its own; B's password is in no process A sees."""
    other = tmp_path / "b"
    other.mkdir(mode=0o700)
    password_b = "dummy-b-" + uuid.uuid4().hex
    agent_root(other, password_b)
    proxy_b = FakeProxy(str(other / "sock" / "proxy.sock"), FakeProxy.Handler)
    proxy_b.requests, proxy_b.posts = [], []
    threading.Thread(target=proxy_b.serve_forever, daemon=True).start()
    lab_b = {**lab, "root": other}
    name_b = f"site-agent-b-{uuid.uuid4().hex[:8]}"
    b_code = SHOW_NEIGHBOURS + "\nimport time; time.sleep(120)\n"
    container_b = subprocess.Popen(
        argv(lab_b, ["python3", "-c", b_code], name=name_b), env=lab["env"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )  # fmt: skip
    try:
        lines = []  # B is up and has looked once it prints its report
        while not lines or not lines[-1].startswith("{"):
            lines.append(container_b.stdout.readline())
            assert lines[-1], "".join(lines)
        b_report = json.loads(lines[-1])
        lab["proxy"].requests.clear()
        a_report = run_python(lab, SHOW_NEIGHBOURS)
    finally:
        subprocess.run(
            ["podman-hpc", "rm", "-f", name_b], env=lab["env"], capture_output=True
        )
        container_b.wait(timeout=60)
        container_b.stdout.close()
        proxy_b.shutdown()
        proxy_b.server_close()
    shared = {n for n in a_report["ns"] if a_report["ns"][n] == b_report["ns"][n]}
    assert shared == set(), shared
    assert a_report["pids"] == b_report["pids"]  # same small private list in each ...
    assert len(a_report["pids"]) <= 4  # ... catatonit, sh/socat, the probe
    assert a_report["environs"] == [DUMMY_PASSWORD]  # its own only
    assert b_report["environs"] == [password_b]
    assert password_b[-6:] not in "".join(a_report["shm"])
    assert len(a_report["shm"]) == 1 and a_report["tmp"] == []
    # Each forwarder reached its own proxy only.
    assert len(lab["proxy"].requests) == 1 and len(proxy_b.requests) == 1
