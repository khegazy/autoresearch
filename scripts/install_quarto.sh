#!/usr/bin/env bash
# Installs Quarto (the docs site builder) into $AUTORESEARCH_SCRATCH/tools/quarto.
# Usage: source scripts/dev_env.sh && bash scripts/install_quarto.sh [version]
set -euo pipefail
version="${1:-1.11.9}"
dest="$AUTORESEARCH_SCRATCH/tools"
mkdir -p "$dest"
curl -sSfL "https://github.com/quarto-dev/quarto-cli/releases/download/v${version}/quarto-${version}-linux-amd64.tar.gz" \
    | tar xz -C "$dest"
ln -sfn "quarto-${version}" "$dest/quarto"
"$dest/quarto/bin/quarto" --version
