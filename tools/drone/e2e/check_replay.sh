#!/usr/bin/env bash
# Run under the project build gate. Use only tracked files plus the pinned Git objects.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export GIT_DIR=$(git rev-parse --absolute-git-dir)
git archive HEAD tools/drone/e2e tools/drone/sim/Sources/ScanSim apps/ios/Modules/DroneKit/Sources | tar -x -C "$work"
cd "$work"
export PYTHONPATH="$work/tools/drone/e2e"
"${PYTHON:-python3}" -c 'from pathlib import Path
from rescore import build
print(build(Path.cwd() / "clean"))'
