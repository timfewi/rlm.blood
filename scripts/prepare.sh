#!/usr/bin/env bash
# Assemble a local workspace from an already reviewed checkout.
set -euo pipefail
source_dir=$(realpath -- "${1:?usage: scripts/prepare.sh /path/to/jit-blood}")/jit
cd "$(dirname "$0")/.."
if [[ ! -f $source_dir/package.blood || ! -d $source_dir/src ]]; then
  echo "Expected the jit library in $source_dir" >&2
  exit 1
fi
if [[ -e vendor/jit || -L vendor/jit || -e workspace.blood || -L workspace.blood ]]; then
  echo "Move the existing vendor/jit and workspace.blood aside before preparing a new workspace." >&2
  exit 1
fi
mkdir -p vendor/jit/src
cp "$source_dir/package.blood" vendor/jit/
cp -R "$source_dir/src/"{frontend,compiler,runtime} vendor/jit/src/
cat >workspace.blood <<'MANIFEST'
Workspace {
    members: ["rlm", "kernel", "vendor/jit"]
    toolchain: "0.0.26"
}
MANIFEST
