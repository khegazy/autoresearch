#!/bin/bash
# The lab's podman-hpc mount program (``PODMANHPC_MOUNT_PROGRAM``, set by ``trial.podman_env``; D-218).
#
# It does what the site's /usr/bin/fuse-overlayfs-wrap (podman-hpc 1.2.2) does, but mounts an image's squashed layer
# only once. The site's wrapper stacks a new squashfuse_ll mount on the layer folder for every container and leaves a
# background step that unmounts the top of that stack when its container ends. The top is busy while any container
# started later still runs, so on a host where agent sessions overlap without pause the mounts of ended containers are
# never removed (722 of them, 5.4 GiB, on the lab host in Dec 2026; D-215, D-216). Here a mounted layer is reused, under
# a lock, and kept for the life of podman's namespace: one mount, and one squashfuse_ll process, per image.
#
# Arguments: those of fuse-overlayfs (``-o lowerdir=...,upperdir=...,workdir=... <mount folder>``), passed on unchanged.
set -u

args="$*"
lower="$(echo "${args}" | sed 's/,upperdir.*//' | sed 's/.*lowerdir=//' | sed 's/.*://')"  # the lowest layer, parsed as the site's wrapper does
if [[ -e "${lower}.squash" ]]; then
    exec 9< "${lower}.squash"
    flock 9  # two containers that start at once must not both mount
    # A layer is mounted already unless the folder is no mount point, or its squashfuse_ll has died (the folder is unreadable).
    if ! mountpoint -q "${lower}" || ! ls "${lower}" > /dev/null 2>&1; then
        umount "${lower}" 2> /dev/null  # a dead mount, if any
        squashfuse_ll "${lower}.squash" "${lower}" || { echo "squash_mount.sh: squashfuse_ll could not mount ${lower}.squash" >&2; exit 1; }
    fi
    exec 9<&-
fi
fuse-overlayfs "$@"
ret=$?
chmod a+rx "${args##* }"  # the mount folder, the last argument, as the site's wrapper does
exit "${ret}"
