#!/bin/bash
# Run the test suite the way a slow, shared CI runner does: pinned to 4 cpus, with 8 workers fighting for them.
#
# GitHub's hosted runners are small and shared, so a test that waits for a fake claude, a subprocess or a socket with a
# bound that is only a few times the normal time fails there and passes on a quiet login node. Every such failure
# has cost a 25-minute CI round (24 Dec 2026), so run this before opening a pull request that adds or changes a
# timing bound. Extra arguments go to pytest, e.g. `scripts/test_slow_runner.sh tests/test_control.py -k stop`.
#
# Usage: source scripts/dev_env.sh && scripts/test_slow_runner.sh [pytest arguments]
# Environment: SLOW_CPUS (default: 4 cpus picked at random from those this shell may use; or a list such as 200-203)
#              SLOW_WORKERS (default 8). Use at most 8 cpus and 16 workers on a shared login node.
set -euo pipefail
cd "$(dirname "$0")/.."

workers="${SLOW_WORKERS:-8}"
cpus="${SLOW_CPUS:-$(python3 -c "import os, random; print(','.join(map(str, sorted(random.sample(sorted(os.sched_getaffinity(0)), min(4, len(os.sched_getaffinity(0))))))))")}"
echo "slow-runner check: cpus ${cpus}, ${workers} workers" >&2

# -m "not site": the site tests need a real cluster, as in CI.
exec taskset -c "${cpus}" uv run --no-sync python -m pytest "${@:-tests}" -q -p no:cacheprovider -m "not site" -n "${workers}" --dist loadfile
