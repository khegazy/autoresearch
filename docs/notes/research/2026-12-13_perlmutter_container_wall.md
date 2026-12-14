---
kind: research
area: sites
status: record
opened: 2026-12-13
---

# Container wall on a Perlmutter login node (13 Dec 2026)

Measured by the lead coding agent on a Perlmutter login node, podman 5.8.2, podman-hpc
1.2.2, pasta 2026_01_20, image `docker.io/library/python:3.12-slim`. The probe is `PROBE`
in `tests/site/test_container_wall.py`; the host served `pong` on TCP (all addresses) and
on a Unix socket mounted at `/sock`. The guide derived from this is
`docs/sites/perlmutter.qmd`.

## Probe reports

| Network setting | host paths | processes | `/tmp`, `/dev/shm` | 127.0.0.1 | 169.254.1.2 | default gateway | Anthropic IPv4 | Anthropic IPv6 | Unix socket |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `pasta:--map-guest-addr,none` | none | 1 | empty | refused | timeout | timeout | open | timeout | pong |
| no `--network` flag (podman default) | none | 1 | empty | refused | **open** | timeout | open | timeout | pong |
| `none` | none | 1 | empty | refused | no route | no route | no route | no AAAA lookup | pong |

## Follow-up checks

1. **What 169.254.1.2 reaches under the default network.** A host server bound only to
   127.0.0.1 was refused; a host server bound to the node's own address was open. A
   direct connection to the node's address from inside the container was refused, because
   pasta copies the host's address into the container, which then connects to itself.
2. **Other pasta options tried.** `--no-map-gw` alone left 169.254.1.2 open.
   `--map-guest-addr,none`, alone or with `--no-map-gw` or `--map-host-loopback,none`,
   closed it while keeping Anthropic reachable.
3. **Mount modules from the environment.** `/etc/podman_hpc/modules.d/*.yaml` declare an
   `env` key for each module (`MOUNT_HOME`, `MOUNT_SCRATCH`, `MOUNT_CFS`, `ENABLE_GPU`).
   With `MOUNT_HOME=1` and `HOME` set in the caller's environment, home was visible inside
   the container (`test_mount_variables_in_the_environment_mount_host_folders`).
4. **Image storage.** `podman-hpc infohpc` gives `graph_root=/images/<uid>_hpc/storage`
   (node-local) and `run_root=/tmp/<uid>_hpc`. A `pull` with `--squash-dir` pointing at the
   lab's folder still created an empty store at `$SCRATCH/storage` (21 KB of metadata). It
   was removed at once. With `SCRATCH` set to the lab's folder for the call, nothing was
   created outside it.
5. **Environment inside the container.** With `env -i` and three variables set, the
   container's environment held only the image's own variables, the variables passed with
   `-e`, and `PODMANHPC_MODULES_DIR`.

## What this does not show

- A logged-in Claude Code session inside such a container (plan proof S12).
- The trial container on a compute node with a GPU and the network off (proof S14).
- Whether one agent container can reach another's processes or sockets when both run at
  once (part of proof S19); each has its own namespaces, so I expect not (reasoning).
