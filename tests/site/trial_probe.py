"""Probe that runs as a trial inside the trial container (used by test_trial_site.py).

Arguments are ``key=value`` pairs, as the trial launcher passes overrides. Everything it
finds goes to ``/out/probe.json``, the only writable path of a trial; the test reads that.
``probe.sleep=<s>`` makes it wait instead (for the cancellation check). ``probe.allocate_gib=<n>``
makes it first touch ``n`` GiB of memory in chunks of 1 GiB (for the memory-limit check), and
combines with ``probe.sleep``. Needs only the standard library, plus torch for the GPU check.
"""

import errno
import json
import os
import socket
import stat
import subprocess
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
CGROUP_LIMITS = (
    "/sys/fs/cgroup/memory.max",  # cgroups v2
    "/sys/fs/cgroup/memory/memory.limit_in_bytes",  # cgroups v1
    "/sys/fs/cgroup/pids.max",  # whether ``--pids-limit`` is enforced inside a step
)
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


def walls() -> dict:
    """The kernel-side walls (TRIAL_LIMITS): filter, capabilities, nested namespaces, GPUs."""
    status = dict(
        line.split(":\t", 1) for line in open("/proc/self/status").read().splitlines()
    )
    try:
        os.unshare(os.CLONE_NEWUSER)
        nested = "created"
    except OSError as e:
        nested = errno.errorcode[e.errno]
    devices = {}
    for name in sorted(os.listdir("/dev")):
        if name.startswith("nvidia") and name[6:].isdigit():
            try:
                os.close(os.open(f"/dev/{name}", os.O_RDWR))
                devices[name] = "opened"
            except OSError as e:
                devices[name] = errno.errorcode[e.errno]
    no_cvd = {k: v for k, v in os.environ.items() if k != "CUDA_VISIBLE_DEVICES"}
    count = subprocess.run(
        [sys.executable, "-c", "import torch; print(torch.cuda.device_count())"],
        env=no_cvd, capture_output=True, text=True, timeout=300,
    ).stdout.strip()  # fmt: skip
    return {
        "seccomp": status["Seccomp"], "cap_eff": status["CapEff"],
        "no_new_privs": status["NoNewPrivs"], "nested_userns": nested,
        "gpu_devices": devices, "gpus_without_cuda_visible_devices": count,
    }  # fmt: skip


if "probe.allocate_gib" in args or "probe.sleep" in args:
    if "probe.allocate_gib" in args:
        # The cgroup limits (memory, pids) this container sees, then 1 GiB chunks written on every page (so the
        # kernel must back them); ``allocated_gib`` holds the chunks done when a kill stops it.
        limits = {p: open(p).read().strip() for p in CGROUP_LIMITS if os.path.exists(p)}
        json.dump(limits, open(f"{OUT}/cgroup_limits.json", "w"))
        chunks = []
        for gib in range(1, int(args["probe.allocate_gib"]) + 1):
            chunks.append(bytearray(2**30))
            for page in range(0, 2**30, os.sysconf("SC_PAGE_SIZE")):
                chunks[-1][page] = 1
            open(f"{OUT}/allocated_gib", "w").write(str(gib))
        open(f"{OUT}/allocation_complete", "w").close()
    if "probe.sleep" in args:
        open(f"{OUT}/sleeping", "w").close()
        time.sleep(float(args["probe.sleep"]))
        open(f"{OUT}/slept", "w").close()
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
            "/probe_write",
        ]
    },
    "sockets": sockets(),
    "processes": sum(n.isdigit() for n in os.listdir("/proc")),
    "gpu": gpu(),
    "walls": walls(),
    "out_listing": sorted(os.listdir(OUT)),
}
try:
    socket.getaddrinfo("api.anthropic.com", 443)
    report["dns"] = "resolved"
except OSError as e:
    report["dns"] = type(e).__name__
with open(f"{OUT}/probe.json", "w") as f:
    json.dump(report, f, indent=2)
