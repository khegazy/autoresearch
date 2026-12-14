#!/usr/bin/env bash
# Install the pinned, patched copy of Lambda's the_lab.api.
#
#   scripts/install_the_lab_api.sh [--no-dashboard] [CLONE_DIR]
#
# 1. Clones https://github.com/LambdaLabsML/the_lab.api at exactly commit 3641d23
#    into CLONE_DIR (default $AUTORESEARCH_SCRATCH/vendor/the_lab.api-pinned) and
#    verifies the full commit hash.
# 2. Applies the patches in vendor/the_lab_api/patches/ with `git am`.
# 3. Installs the clone, with its dependencies fixed by the clone's uv.lock, into
#    $AUTORESEARCH_SCRATCH/venvs/the_lab (Python 3.12, via uv).
# 4. Builds the dashboard from the clone's own sources and lockfile (patch P10)
#    when npm is available; --no-dashboard skips it.
#
# Safe to run again: an existing clone that is already at the pinned commit plus
# exactly these patches is left alone. Any other state stops the script with a
# message; delete the clone to start over. See docs/design/the_lab_api.qmd.
set -euo pipefail

PIN=3641d237d4d223b6bd0d7f5c1f3a0a73d8e59ceb
URL=https://github.com/LambdaLabsML/the_lab.api.git

fail() { echo "install_the_lab_api.sh: $*" >&2; exit 1; }

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Sets AUTORESEARCH_SCRATCH (or fails) and keeps the uv cache and Python builds there.
# shellcheck source=dev_env.sh
source "$repo_root/scripts/dev_env.sh" || fail "set AUTORESEARCH_SCRATCH or SCRATCH"

build_dashboard=1
clone=""
for arg in "$@"; do
    case "$arg" in
        --no-dashboard) build_dashboard=0 ;;
        -h | --help) sed -n '2,/^set -e/p' "${BASH_SOURCE[0]}" | sed '$d'; exit 0 ;;
        -*) fail "unknown option $arg" ;;
        *) [ -z "$clone" ] || fail "more than one clone directory given"; clone="$arg" ;;
    esac
done
clone="${clone:-$AUTORESEARCH_SCRATCH/vendor/the_lab.api-pinned}"
venv="$AUTORESEARCH_SCRATCH/venvs/the_lab"

mapfile -t patches < <(find "$repo_root/vendor/the_lab_api/patches" -name '*.patch' | sort)
[ "${#patches[@]}" -gt 0 ] || fail "no patches in vendor/the_lab_api/patches"

# git must not run anything from the clone's configuration or the user's hooks.
git_() { git -C "$clone" -c core.hooksPath=/dev/null -c commit.gpgsign=false \
    -c user.name="autoresearch patches" -c user.email="noreply@localhost" "$@"; }

# --- 1. clone at the pinned commit ------------------------------------------
if [ ! -e "$clone" ]; then
    mkdir -p "$(dirname "$clone")"
    git clone --quiet --no-checkout "$URL" "$clone"
    git_ checkout --quiet --detach "$PIN"
fi
[ -d "$clone/.git" ] || fail "$clone exists but is not a git clone"
[ "$(git_ remote get-url origin)" = "$URL" ] || fail "$clone: origin is not $URL"
git_ cat-file -e "$PIN^{commit}" || fail "$clone does not contain commit $PIN"
# Untracked files count too: a stray module in the package would be importable.
[ -z "$(git_ status --porcelain)" ] || fail "$clone has uncommitted changes or untracked files"

# --- 2. apply the patches, or recognise that they are applied ----------------
# `git patch-id --stable` identifies a diff regardless of commit hash or message. A
# commit with no patch id of its own (an empty commit or a merge) is counted as "none",
# so it can never pass for the series.
head="$(git_ rev-parse HEAD)"
if [ "$head" = "$PIN" ]; then
    git_ am --quiet "${patches[@]}" || { git_ am --abort || true; fail "a patch does not apply to $PIN"; }
else
    expected="$(for p in "${patches[@]}"; do git patch-id --stable < "$p" | cut -d' ' -f1; done)"
    actual="$(git_ rev-list --reverse "$PIN..$head" | while read -r c; do
        id="$(git_ show "$c" | git patch-id --stable | cut -d' ' -f1)"; echo "${id:-none}"; done)"
    [ "$(git_ merge-base "$PIN" "$head")" = "$PIN" ] && [ "$actual" = "$expected" ] \
        || fail "$clone is not $PIN plus exactly the patches in vendor/the_lab_api/patches"
fi

# --- 3. virtual environment with the clone's locked dependencies -------------
(cd "$clone" && UV_PROJECT_ENVIRONMENT="$venv" uv sync --locked --python 3.12 --quiet)
"$venv/bin/python" - "$clone" <<'PY'
import pathlib, sys
from the_lab.executors.slurm import SlurmExecutor
import the_lab
assert pathlib.Path(the_lab.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())
assert hasattr(SlurmExecutor, "abandon_submission") and hasattr(SlurmExecutor, "find_job")
PY

# --- 4. dashboard from the pinned sources (P10) ------------------------------
if [ "$build_dashboard" = 1 ] && [ ! -f "$clone/the_lab/static/index.html" ]; then
    if command -v npm > /dev/null; then
        export npm_config_cache="$AUTORESEARCH_SCRATCH/cache/npm"
        (cd "$clone/dashboard" && npm ci --no-audit --no-fund && npm run build)
    else
        echo "install_the_lab_api.sh: npm not found; the dashboard was not built (the API works)." >&2
    fi
fi

echo "the_lab.api $PIN plus ${#patches[@]} patches: $clone"
echo "environment: $venv"
