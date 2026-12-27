#!/bin/bash
# The lab's podman-hpc mount program on a login node (``PODMANHPC_MOUNT_PROGRAM``, set by ``trial.podman_env``; D-218).
#
# It does what the site's /usr/bin/fuse-overlayfs-wrap (podman-hpc 1.2.2) does, but mounts an image's squashed layer
# only once. The site's wrapper stacks a new squashfuse_ll mount on the layer folder for every container and leaves a
# background step that unmounts the top of that stack when its container ends. The top is busy while any container
# started later still runs, so on a host where agent sessions overlap without pause the mounts of ended containers are
# never removed (722 of them, 5.4 GiB, on the lab host in Dec 2026; D-215, D-216). Here a mounted layer is reused, under
# a lock, and kept for the life of podman's namespace: one mount, and one squashfuse_ll process, per image. Not for a
# Slurm step: Slurm ends a step's processes with it, so a mount shared by two trials would die with the first.
#
# Arguments: those of fuse-overlayfs (``-o lowerdir=...,upperdir=...,workdir=... <mount folder>``), passed on unchanged.
set -u

fail() { echo "squash_mount.sh: $*" >&2; exit 1; }
args="$*"
lower="$(echo "${args}" | sed 's/,upperdir.*//' | sed 's/.*lowerdir=//' | sed 's/.*://')"  # the lowest layer, parsed as the site's wrapper does
if [[ -e "${lower}.squash" ]]; then
    exec 9< "${lower}.squash"
    flock -w 60 9 || fail "no lock on ${lower}.squash in 60 s"  # two containers that start at once must not both mount
    # 0: mounted and readable. A hung squashfuse_ll (124) must not hold every start, nor get a mount stacked on it.
    timeout 10 mountpoint -q "${lower}"
    state=$?
    if [[ ${state} -eq 0 ]]; then
        timeout 10 stat -c '' "${lower}/." > /dev/null 2>&1
        state=$?
    fi
    [[ ${state} -eq 124 ]] && fail "${lower} does not answer in 10 s"
    if [[ ${state} -ne 0 ]]; then  # not mounted, or its squashfuse_ll has died (the folder is unreadable)
        umount "${lower}" 2> /dev/null  # a dead mount, if any
        # 9<&-: squashfuse_ll stays in the background with every descriptor it was given, and would hold the lock for good
        squashfuse_ll "${lower}.squash" "${lower}" 9<&- || fail "squashfuse_ll could not mount ${lower}.squash"
    fi
    exec 9<&-
fi
fuse-overlayfs "$@"
ret=$?
chmod a+rx "${args##* }"  # the mount folder, the last argument, as the site's wrapper does
exit "${ret}"
