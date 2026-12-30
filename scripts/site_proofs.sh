#!/bin/bash
# Run the site test files behind the machinery proofs S1 to S19 (graduation check G1, docs/graduation/proofs.md), one file
# at a time and never two at once, each with the environment it needs. Run it on a login node with no lab running: the
# script refuses if the test lab's state/serve.lock exists (a lab manager on any node), if a `lab_manager serve` of this
# user runs here, or if another run of this script holds its lock file. A site test started by hand elsewhere it cannot see.
#
# Usage: source scripts/dev_env.sh && scripts/site_proofs.sh [file ...]     (default: every file, cheapest first)
#   A file is named relative to tests/site; ../the_lab_api/test_slurm_site.py (S15's submit part) runs under the pinned
#   the_lab.api's own Python with --confcutdir, as in CI.
# Environment (never written into this repository):
#   AUTORESEARCH_PRIVATE_TEST_LAB   the test lab's private repository (required; also passed as AUTORESEARCH_PRIVATE and,
#                                   unless set, its lab.yaml as AUTORESEARCH_LAB_YAML)
#   AUTORESEARCH_GPU_ALLOCATION     the allocation of the Slurm jobs (required; about 13 debug jobs, at most 2 at a time)
#   AUTORESEARCH_CLAUDE_TOKEN_FILE  the agents' Claude token file (required by the two real-Claude files)
#   AUTORESEARCH_TRIAL_IMAGE        default localhost/autoresearch-trial:phase1 (the test lab's trial image)
#   AUTORESEARCH_RUN_S2=1           also run the hour-long S2 test of test_claude_site.py (left out by default)
#   AUTORESEARCH_RUN_S15, _PACKING, _MEMORY  default 1 (the opt-in Slurm tests); set to "" to leave one out
#   AUTORESEARCH_WANDB_KEY_FILE ... test_wandb_site.py is skipped without its own variables (see its docstring)
#   AUTORESEARCH_PROOFS_OUT         output folder (default $AUTORESEARCH_SCRATCH/acceptance/site_proofs/<UTC time>)
# Output: <out>/<file>.log holds pytest's full output (-s: the measured facts); <out>/summary.txt holds only the commit,
# counts, durations, test ids and skip locations, never a failure's reason, which can quote a test's private input.
#
# Every file runs with the Python of $AUTORESEARCH_SCRATCH/venvs/site-proofs, synced here from uv.lock with the `examples`
# extra: the scorer and trial tests score the test problem in this process, which needs torch. test_trial_site.py also
# imports the pinned the_lab.api (scripts/install_the_lab_api.sh), from its clone and its environment's packages.
set -uo pipefail
cd "$(dirname "$0")/.."
: "${AUTORESEARCH_SCRATCH:?source scripts/dev_env.sh first}"
export AUTORESEARCH_PRIVATE_TEST_LAB="${AUTORESEARCH_PRIVATE_TEST_LAB:?set it to the test lab private repository}"
: "${AUTORESEARCH_GPU_ALLOCATION:?set it to the GPU allocation}"
: "${AUTORESEARCH_CLAUDE_TOKEN_FILE:?set it to the Claude token file}"
export AUTORESEARCH_GPU_ALLOCATION AUTORESEARCH_CLAUDE_TOKEN_FILE AUTORESEARCH_PRIVATE="${AUTORESEARCH_PRIVATE_TEST_LAB}"
export AUTORESEARCH_LAB_YAML="${AUTORESEARCH_LAB_YAML:-${AUTORESEARCH_PRIVATE_TEST_LAB}/lab.yaml}"
export AUTORESEARCH_TRIAL_IMAGE="${AUTORESEARCH_TRIAL_IMAGE:-localhost/autoresearch-trial:phase1}"
export AUTORESEARCH_RUN_S15="${AUTORESEARCH_RUN_S15-1}" AUTORESEARCH_RUN_PACKING="${AUTORESEARCH_RUN_PACKING-1}" AUTORESEARCH_RUN_MEMORY="${AUTORESEARCH_RUN_MEMORY-1}"
venv="${AUTORESEARCH_SCRATCH}/venvs/site-proofs"
UV_PROJECT_ENVIRONMENT="${venv}" uv sync --frozen --extra examples --quiet || { echo "site_proofs.sh: uv sync of ${venv} failed" >&2; exit 1; }
export AUTORESEARCH_SCORER_PYTHON="${venv}/bin/python"  # test_trial_site.py scores on the login node with it (torch)
podman=(env -i PATH=/usr/bin:/bin HOME="${AUTORESEARCH_SCRATCH}/podman" SCRATCH="${AUTORESEARCH_SCRATCH}/podman" USER="${USER}" podman-hpc)
out="${AUTORESEARCH_PROOFS_OUT:-${AUTORESEARCH_SCRATCH}/acceptance/site_proofs/$(date -u +%Y%m%dT%H%M%SZ)}"
mkdir -p "${out}" && chmod 700 "${out}" || { echo "site_proofs.sh: cannot make ${out}" >&2; exit 1; }
# One run at a time, on every node that shares the scratch folder; pytest does not inherit the lock (9>&-).
exec 9> "${AUTORESEARCH_SCRATCH}/acceptance/site_proofs.lock"
flock -n 9 || { echo "site_proofs.sh: another run holds ${AUTORESEARCH_SCRATCH}/acceptance/site_proofs.lock" >&2; exit 3; }
files=("$@")
[[ ${#files[@]} -gt 0 ]] || files=(test_container_wall.py test_fetch_site.py test_control_site.py test_agent_image.py test_sessions_site.py
    test_walls_site.py test_review_test_site.py test_scorer_site.py test_trial_site.py ../the_lab_api/test_slurm_site.py test_submission_site.py test_candidates_site.py
    test_baseline_site.py test_pulls_site.py test_wandb_site.py test_checkers_claude_site.py test_claude_site.py)
echo "start $(date -u +%FT%TZ) commit $(git rev-parse --short HEAD) ($(git status --porcelain | wc -l) uncommitted) image ${AUTORESEARCH_TRIAL_IMAGE}" >> "${out}/summary.txt"
failed=0
for f in "${files[@]}"; do
    [[ -f "tests/site/${f}" ]] || { echo "site_proofs.sh: no tests/site/${f}" >&2; exit 2; }
    log="${out}/${f##*/}.log"
    # A real lab's private repository is never under /tmp; the unit tests of other worktrees start fake labs there.
    if [[ -e "${AUTORESEARCH_PRIVATE_TEST_LAB}/state/serve.lock" ]] || pgrep -u "${USER}" -af "autoresearch.lab_manager serve" | grep -v -q " /tmp/"; then
        echo "site_proofs.sh: a lab manager runs (the test lab's state/serve.lock exists, or a serve of ${USER} runs on this node); stop it first" | tee -a "${out}/summary.txt" >&2; exit 3
    fi
    k=""; [[ "${f}" == test_claude_site.py && -z "${AUTORESEARCH_RUN_S2:-}" ]] && k="not s2"
    python=("${venv}/bin/python") path="${PWD}" extra=()
    [[ "${f}" == test_trial_site.py ]] && path="${PWD}:${AUTORESEARCH_SCRATCH}/vendor/the_lab.api-pinned:${AUTORESEARCH_SCRATCH}/venvs/the_lab/lib/python3.12/site-packages"
    # The patched the_lab.api's own tests run, as in CI, under its Python, which cannot import the lab (CLAUDE.md).
    [[ "${f}" == ../the_lab_api/* ]] && python=("${AUTORESEARCH_SCRATCH}/venvs/the_lab/bin/python") path="" extra=(--confcutdir tests/the_lab_api)
    t0=$(date +%s)
    PYTHONPATH="${path}" timeout --kill-after=120 7200 "${python[@]}" -m pytest "tests/site/${f}" "${extra[@]}" -m site -k "${k}" -s -q -rfEs -p no:cacheprovider > "${log}" 2>&1 9>&-
    rc=$?
    [[ ${rc} -eq 0 ]] || failed=1
    echo "${f} exit ${rc} $(( $(date +%s) - t0 ))s | $(tail -n 1 "${log}" | tr -d '=' | cut -c1-120) | zombies $(ps -u "${USER}" -o stat= | grep -c Z) | containers $("${podman[@]}" ps -a -q 2> /dev/null | wc -l)" >> "${out}/summary.txt"
    grep -E "^(FAILED|ERROR) tests/" "${log}" | sed -E 's/ - .*//' | cut -c1-200 >> "${out}/summary.txt"
    grep -E "^SKIPPED " "${log}" | sed -E 's/^(SKIPPED \[[0-9]+\] [^:]+:[0-9]+).*/\1/' | cut -c1-120 >> "${out}/summary.txt"
done
echo "done $(date -u +%FT%TZ)" >> "${out}/summary.txt"
echo "site_proofs.sh: summary in ${out}/summary.txt" >&2
exit "${failed}"
