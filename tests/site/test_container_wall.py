"""Site test: what an agent or trial container can see and reach on an HPC login node.

Run on a Perlmutter login node with ``uv run pytest -m site tests/site``. It starts small
servers on the host (loopback TCP and a Unix socket), runs a probe inside podman-hpc
containers with the lab's flags, and asserts the wall holds. Findings and their meaning
are written up in ``docs/sites/perlmutter.qmd``; rerun this after any podman-hpc update,
on a new site, or before trusting a new container flag.
"""

import json
import os
import shutil
import socket
import subprocess
import threading
from pathlib import Path

import pytest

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
    "uds": uds,
}))
"""


@pytest.fixture(scope="module")
def host(tmp_path_factory):
    """Serve 'pong' on host TCP (all addresses) and on a Unix socket; pull the image once.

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
                conn, _ = s.accept()
                conn.sendall(b"pong")
                conn.close()

        threading.Thread(target=serve, daemon=True).start()
    # podman-hpc keeps its default image store under $SCRATCH/storage; pointing SCRATCH
    # at the lab's folder keeps it there.
    env = {"PATH": "/usr/bin:/bin", "HOME": str(scratch), "SCRATCH": str(scratch)}
    subprocess.run(
        ["podman-hpc", "pull", IMAGE], env=env, check=True, capture_output=True
    )
    return {"port": servers[0].getsockname()[1], "sock_dir": sock_dir, "env": env}


def probe(host, network, extra_env=None, extra_args=()):
    """Run PROBE in a fresh container (``network=None``: podman's default) and return
    its JSON report."""
    env = host["env"] | (extra_env or {})
    network_flag = [] if network is None else ["--network", network]
    cmd = ["podman-hpc", "run", "--rm", *network_flag, *extra_args,
           "-e", f"PROBE_PORT={host['port']}", "-e", f"ANTHROPIC_V4={ANTHROPIC_V4}", "-e", f"HOST_HOME={os.environ['HOME']}",
           "-v", f"{host['sock_dir']}:/sock", IMAGE, "python", "-c", PROBE]  # fmt: skip
    out = subprocess.run(
        cmd, env=env, check=True, capture_output=True, text=True, timeout=180
    )
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_agent_container_is_walled(host):
    r = probe(host, AGENT_NETWORK)
    assert r["host_paths"] == []  # no /global, /pscratch or home
    assert (
        r["processes"] == 1 and r["tmp"] == [] and r["shm"] == []
    )  # private pid, /tmp, shm
    assert r["loopback"] != "open" and r["host_containers_internal"] != "open"
    assert all(v != "open" for v in r["gateways"].values())
    assert r["uds"] == "pong"  # the proxy's socket is the one way out to the lab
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
