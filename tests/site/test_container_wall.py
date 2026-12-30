"""Site test: what an agent or trial container can see and reach on an HPC login node.

Run on a Perlmutter login node with ``scripts/site_proofs.sh test_container_wall.py`` (one site file at a time). It starts small
servers on the host (loopback TCP and a Unix socket), runs a probe inside podman-hpc
containers with the lab's flags, and asserts the wall holds. Findings and their meaning
are written up in ``docs/sites/perlmutter.qmd``; rerun this after any podman-hpc update,
on a new site, or before trusting a new container flag.
"""

import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import uuid
from pathlib import Path

import pytest
from autoresearch.trial import podman_env

from helpers import run_container

pytestmark = [
    pytest.mark.site,
    pytest.mark.skipif(shutil.which("podman-hpc") is None, reason="needs podman-hpc"),
]

IMAGE = "docker.io/library/python:3.12-slim"
# Agents need Anthropic but must not reach the host: by default pasta maps the address
# 169.254.1.2 (host.containers.internal) onto the node's own address (measured
# 2026-12-13, podman 5.8.2, pasta 2026_01_20).
AGENT_NETWORK = "pasta:--map-guest-addr,none"
ANTHROPIC_V4 = "160.79.104.10"  # api.anthropic.com, IPv4 (Perlmutter site test, T4c)

# Runs inside the container with only the Python standard library; prints one JSON object.
PROBE = r"""
import json, os, socket, struct
def tcp(host, port):
    s = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
    s.settimeout(4)
    try:
        s.connect((host, port))
        return "open"
    except Exception as e:
        return type(e).__name__
    finally:
        s.close()
port = int(os.environ["PROBE_PORT"])
routes = [l.split() for l in open("/proc/net/route").read().splitlines()[1:]]
gateways = [socket.inet_ntoa(struct.pack("<L", int(r[2], 16))) for r in routes if r[1] == "00000000"]
try:
    u = socket.socket(socket.AF_UNIX); u.settimeout(4); u.connect("/sock/s.sock")
    uds = u.recv(4).decode()
except Exception as e:
    uds = type(e).__name__
try:
    open("/sock/planted", "w").close()
    sock_write = "allowed"
except OSError as e:
    sock_write = e.errno
try:
    v6 = [a[4][0] for a in socket.getaddrinfo("api.anthropic.com", 443) if a[0] == socket.AF_INET6]
except Exception:
    v6 = []
print(json.dumps({
    "env": sorted(os.environ),
    "host_paths": [p for p in ("/global", "/pscratch", os.environ.get("HOST_HOME", "/-")) if os.path.exists(p)],
    "processes": sum(p.isdigit() for p in os.listdir("/proc")),
    "tmp": os.listdir("/tmp"), "shm": os.listdir("/dev/shm"),
    "loopback": tcp("127.0.0.1", port),
    "host_containers_internal": tcp("169.254.1.2", port),
    "gateways": {g: tcp(g, port) for g in gateways},
    "anthropic_v4": tcp(os.environ["ANTHROPIC_V4"], 443),
    "anthropic_v6": tcp(v6[0], 443) if v6 else "no AAAA record",
    "uds": uds, "sock_write": sock_write,
}))
"""


@pytest.fixture(scope="module")
def host(tmp_path_factory):
    """Serve 'pong' on host TCP (all addresses) and on a Unix socket; pull the image if absent.

    Binding all addresses covers both routes a container might use: the host's loopback
    and the node's own address, which podman's default maps to 169.254.1.2.
    """
    scratch = Path(os.environ.get("AUTORESEARCH_SCRATCH", "")) / "podman"
    if not scratch.parent.is_dir():
        pytest.skip("source scripts/dev_env.sh first (needs AUTORESEARCH_SCRATCH)")
    sock_dir = tmp_path_factory.mktemp("sock")
    servers = [socket.create_server(("0.0.0.0", 0)), socket.socket(socket.AF_UNIX)]  # noqa: S104
    servers[1].bind(str(sock_dir / "s.sock"))
    servers[1].listen()
    for server in servers:

        def serve(s=server):
            while True:
                try:
                    conn, _ = s.accept()
                except OSError:  # closed at the end of the module
                    return
                conn.sendall(b"pong")
                conn.close()

        threading.Thread(target=serve, daemon=True).start()
    # podman-hpc keeps its default image store under $SCRATCH/storage; pointing SCRATCH
    # at the lab's folder keeps it there.
    env = podman_env(scratch)
    # Pulled only when absent: Docker Hub refuses an anonymous pull ("toomanyrequests") once the node's address
    # has made too many (measured 24 Dec 2026, after about 25 test runs on one node), which errored both tests of this module.
    if subprocess.run(["podman-hpc", "image", "exists", IMAGE], env=env).returncode:
        subprocess.run(
            ["podman-hpc", "pull", IMAGE], env=env, check=True, capture_output=True
        )
    yield {"port": servers[0].getsockname()[1], "sock_dir": sock_dir, "env": env}
    for server in (
        servers
    ):  # a listener left open fails S11's check that this process holds no TCP port
        with contextlib.suppress(OSError):
            server.shutdown(
                socket.SHUT_RDWR
            )  # wakes the accept() of its thread (close() alone does not on Linux)
        server.close()


def probe(host, network, extra_env=None, extra_args=()):
    """Run PROBE in a fresh container (``network=None``: podman's default) and return
    its JSON report."""
    env = host["env"] | (extra_env or {})
    network_flag = [] if network is None else ["--network", network]
    cmd = ["podman-hpc", "run", "--rm", *network_flag, *extra_args,
           "-e", f"PROBE_PORT={host['port']}", "-e", f"ANTHROPIC_V4={ANTHROPIC_V4}", "-e", f"HOST_HOME={os.environ['HOME']}",
           "-v", f"{host['sock_dir']}:/sock:ro", IMAGE, "python", "-c", PROBE]  # fmt: skip
    out = run_container(cmd, env=env, check=True, timeout=180)
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.selfcheck
def test_agent_container_is_walled(host):
    r = probe(host, AGENT_NETWORK)
    assert r["host_paths"] == []  # no /global, /pscratch or home
    assert (
        r["processes"] == 1 and r["tmp"] == [] and r["shm"] == []
    )  # private pid, /tmp, shm
    assert r["loopback"] != "open" and r["host_containers_internal"] != "open"
    assert all(v != "open" for v in r["gateways"].values())
    # The proxy's socket is the one way out to the lab. Mounted read-only, connect() still
    # works but the agent cannot fill the folder (on /tmp, which is memory-backed).
    assert r["uds"] == "pong" and r["sock_write"] == 30  # EROFS
    assert r["anthropic_v4"] == "open"
    assert not any(k.startswith(("MOUNT_", "ENABLE_", "SLURM")) for k in r["env"])


def test_default_network_reaches_the_host(host):
    """Documents why AGENT_NETWORK exists: with no --network flag, podman 5.8 maps
    169.254.1.2 to the node's own address, so a container reaches any host service
    bound to it or to 0.0.0.0. If this starts failing, podman changed."""
    assert probe(host, None)["host_containers_internal"] == "open"


def test_trial_container_has_no_network(host):
    r = probe(host, "none")
    assert r["anthropic_v4"] != "open" and r["host_containers_internal"] != "open"
    assert r["uds"] == "pong"  # a mounted socket still works: mount none into trials


def test_mount_variables_in_the_environment_mount_host_folders(host):
    """podman-hpc modules turn on from environment variables, not only flags.

    With MOUNT_HOME set, home appears inside the container, so the lab must start
    containers from a cleaned environment (it passes ``env=`` explicitly).
    """
    r = probe(
        host, AGENT_NETWORK, extra_env={"MOUNT_HOME": "1", "HOME": os.environ["HOME"]}
    )
    assert os.environ["HOME"] in r["host_paths"]


# Prints, as JSON, whether each "host:port" in TARGETS answered with NONCE. Runs both on the
# host and inside a container. Checking the nonce, not just the connection, keeps the test
# honest on a shared login node, where another user's service may hold the same port.
READ_NONCE = r"""
import json, os, socket
def answer(target):
    host, port = target.rsplit(":", 1)
    try:
        with socket.create_connection((host, int(port)), timeout=4) as s:
            return s.recv(64).decode(errors="replace") == os.environ["NONCE"]
    except Exception:
        return False
print(json.dumps({t: answer(t) for t in os.environ["TARGETS"].split(",")}))
"""


@pytest.mark.selfcheck
def test_forwarder_in_one_container_is_private_to_it(host):
    """Spike SP-fwd (build order): an agent's TCP-to-socket forwarder listens inside its
    own container, on loopback (as the_lab.api's client expects) and, to be thorough, on
    all addresses. Neither the host nor a second agent container may reach it."""
    nonce = uuid.uuid4().hex
    loop_port, any_port = 47011, 47012  # fixed inside the container's own namespace
    serve = (
        "import socket, threading\n"
        "def run(addr):\n"
        "    s = socket.create_server(addr)\n"
        "    while True:\n"
        "        c, _ = s.accept(); c.sendall(NONCE.encode()); c.close()\n"
        f"NONCE = {nonce!r}\n"
        f"threading.Thread(target=run, args=(('127.0.0.1', {loop_port}),)).start()\n"
        f"run(('0.0.0.0', {any_port}))\n"
    )
    name = f"spfwd-{nonce[:12]}"
    run_container(
        ["podman-hpc", "run", "-d", "--rm", "--name", name, "--network", AGENT_NETWORK,
         IMAGE, "python", "-c", serve],
        env=host["env"], check=True, timeout=180,
    )  # fmt: skip
    try:
        # The forwarder works from inside its own container (else the test proves nothing).
        own = subprocess.run(
            ["podman-hpc", "exec", "-e", f"NONCE={nonce}", "-e",
             f"TARGETS=127.0.0.1:{loop_port},127.0.0.1:{any_port}", name,
             "python", "-c", READ_NONCE],
            env=host["env"], check=True, capture_output=True, text=True, timeout=120,
        )  # fmt: skip
        assert set(json.loads(own.stdout).values()) == {True}
        node = socket.gethostbyname(socket.gethostname())
        targets = ",".join(
            f"{h}:{p}" for h in ("127.0.0.1", node) for p in (loop_port, any_port)
        )
        from_host = subprocess.run(
            [sys.executable, "-c", READ_NONCE], env={"NONCE": nonce, "TARGETS": targets},
            check=True, capture_output=True, text=True, timeout=120,
        )  # fmt: skip
        from_other = run_container(
            ["podman-hpc", "run", "--rm", "--network", AGENT_NETWORK,
             "-e", f"NONCE={nonce}", "-e", f"TARGETS={targets}",
             IMAGE, "python", "-c", READ_NONCE],
            env=host["env"], check=True, timeout=180,
        )  # fmt: skip
        assert not any(json.loads(from_host.stdout).values())
        assert not any(json.loads(from_other.stdout.strip().splitlines()[-1]).values())
    finally:
        subprocess.run(["podman-hpc", "rm", "-f", name], env=host["env"],
                       capture_output=True, timeout=120)  # fmt: skip
