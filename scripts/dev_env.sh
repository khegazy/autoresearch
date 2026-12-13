# Source this file (`source scripts/dev_env.sh`) before developing autoresearch on an HPC site.
#
# It keeps every large or regenerable file (Python installs, the virtual environment, the
# uv and pre-commit caches) on the scratch filesystem instead of the home quota. The root
# is $AUTORESEARCH_SCRATCH, which defaults to $SCRATCH/projects/autoresearch (NERSC sets
# $SCRATCH). Scratch is purged at NERSC after weeks without access, so everything here
# must be rebuildable with `uv sync`; nothing irreplaceable may live under this root.

if [ -z "${AUTORESEARCH_SCRATCH:-}" ]; then
    if [ -z "${SCRATCH:-}" ]; then
        echo "dev_env.sh: set AUTORESEARCH_SCRATCH or SCRATCH first" >&2
        return 1
    fi
    export AUTORESEARCH_SCRATCH="$SCRATCH/projects/autoresearch"
fi

export UV_CACHE_DIR="$AUTORESEARCH_SCRATCH/cache/uv"
export UV_PYTHON_INSTALL_DIR="$AUTORESEARCH_SCRATCH/python"
export UV_PROJECT_ENVIRONMENT="$AUTORESEARCH_SCRATCH/venvs/autoresearch"
export PRE_COMMIT_HOME="$AUTORESEARCH_SCRATCH/cache/pre-commit"
mkdir -p "$UV_CACHE_DIR" "$UV_PYTHON_INSTALL_DIR" "$PRE_COMMIT_HOME"
# Tools such as Quarto write caches under $XDG_CACHE_HOME (default ~/.cache).
export XDG_CACHE_HOME="$AUTORESEARCH_SCRATCH/cache"
# Quarto renders the docs site; install it with scripts/install_quarto.sh if absent.
if [ -d "$AUTORESEARCH_SCRATCH/tools/quarto/bin" ]; then
    export PATH="$AUTORESEARCH_SCRATCH/tools/quarto/bin:$PATH"
fi
