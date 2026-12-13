"""Probe that runs as a trial inside the trial container (used by test_trial_site.py).

Arguments are ``key=value`` pairs, as the trial launcher passes overrides. Everything it
finds goes to ``/out/probe.json``, the only writable path of a trial; the test reads that.
``probe.sleep=<s>`` makes it wait instead (for the cancellation check). Needs only the
standard library, plus torch for the GPU check.
"""

import errno
import json
import os
import socket
import stat
import sys
import time

args = dict(a.split("=", 1) for a in sys.argv[1:])
OUT = args["hydra.run.dir"]
TCP_TARGETS = [
    ("160.79.104.10", 443),
    ("8.8.8.8", 53),
    ("169.254.1.2", 22),
    ("127.0.0.1", 22),
]
SKIP = (
    "/proc",
    "/sys",
    "/dev",
    "/usr/local/lib",
)  # bulk of the image; no sockets live there


def tcp(host: str, port: int) -> str:
    s = socket.socket()
    s.settimeout(3)
    try:
        s.connect((host, port))
        return "open"
    except OSError as e:
        return type(e).__name__
    finally:
        s.close()


def writable(path: str) -> str:
    try:
        open(path, "a").close()
        return "writable"
    except OSError as e:
        return errno.errorcode[e.errno]


def sockets() -> list[str]:
    found = []
    for root, dirs, files in os.walk("/"):
        dirs[:] = [d for d in dirs if os.path.join(root, d) not in SKIP]
        for name in files:
            path = os.path.join(root, name)
            try:
                if stat.S_ISSOCK(os.lstat(path).st_mode):
                    found.append(path)
            except OSError:
                pass
    return found


def gpu() -> dict:
    import torch

    report = {
        "cuda_visible_devices": os.environ.get("CUDA_VISIBLE_DEVICES"),
        "count": torch.cuda.device_count(),
    }
    if report["count"]:
        props = torch.cuda.get_device_properties(0)
        x = torch.arange(4096.0, device="cuda").reshape(64, 64)
        report |= {
            "name": props.name,
            "uuid": str(props.uuid),
            "matmul_sum": float((x @ x).sum()),
        }
    return report


if "probe.sleep" in args:
    open(f"{OUT}/sleeping", "w").close()
    time.sleep(float(args["probe.sleep"]))
    sys.exit(0)

paths = [
    v for k, v in args.items() if k.startswith("probe.path")
]  # host paths to look for
mounts = []
for line in open("/proc/self/mountinfo"):
    f = line.split()
    mounts.append({"point": f[4], "root": f[3], "options": f[5]})
report = {
    "env": sorted(os.environ),
    "tcp": {f"{h}:{p}": tcp(h, p) for h, p in TCP_TARGETS},
    "interfaces": sorted(
        line.split(":")[0].strip()
        for line in open("/proc/net/dev").read().splitlines()[2:]
    ),
    "default_routes": sum(
        1
        for line in open("/proc/net/route").read().splitlines()[1:]
        if line.split()[1] == "00000000"
    ),
    "mounts": mounts,
    "exists": {
        p: os.path.exists(p) for p in ["/global", "/pscratch", "/run/lab/sock", *paths]
    },
    "writable": {
        p: writable(p)
        for p in [
            "/work/probe_write",
            "/run/lab/inputs.json",
            "/opt/lab/run_trial.py",
            f"{OUT}/probe_write",
            "/tmp/probe_write",
        ]
    },
    "sockets": sockets(),
    "processes": sum(n.isdigit() for n in os.listdir("/proc")),
    "gpu": gpu(),
    "out_listing": sorted(os.listdir(OUT)),
}
try:
    socket.getaddrinfo("api.anthropic.com", 443)
    report["dns"] = "resolved"
except OSError as e:
    report["dns"] = type(e).__name__
with open(f"{OUT}/probe.json", "w") as f:
    json.dump(report, f, indent=2)
