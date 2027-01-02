#!/usr/bin/env bash
# Run from this worktree. Requires the shared offline rounded gate and its Python environment.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
source "$HOME/hw-tools/swift/env.sh"
ref=$(git rev-parse --verify "${1:-HEAD}^{commit}")
kit="$PWD/apps/ios/Modules/DroneKit"
rounded="$HOME/.cache/drone-scan/out/rounded/bias"
mkdir -p "$kit/.swift-scratch"
run=$(mktemp -d "$kit/.swift-scratch/landing-gate.XXXXXXXX")
echo "$run"
cp -r "$rounded/F" "$run/"
# The offline F snapshot omits the targets of Sortie's ScanSim links.
# Restore the four files compare.prepare reads from the same pinned tree.
git archive 2df255520 tools/drone/sim/Sources/ScanSim/{Footprint,Reachability,Stereo,Surface}.swift |
  tar -x -C "$run/F"
# Relocate only the work directory. Keep the supplied pilot and batch command intact.
sed "s|^out=.*|out=\"$run\"|" "$rounded/gate" > "$run/gate"
"$HOME/.cache/drone-scan/bin/compile" timeout -k 5 285 bash "$run/gate" "$ref"
python3 "$kit/Experiments/check_gate.py" "$run/gate-${ref:0:9}"
