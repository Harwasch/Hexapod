#!/usr/bin/env bash
# Run from the repository root. Reproduce the original guarded flights
# without coupling the tracker comparison to later planner/guard changes.
set -euo pipefail
export OUT="$HOME/.cache/drone-scan/out/c"
export TMPDIR="$HOME/.cache/drone-scan/tmp" HEAVY_CPUS=4
export P=apps/ios/Modules/DroneTrack
mkdir -p "$OUT/replay/path"
export fixed
fixed=$(mktemp -d "$TMPDIR/c-replay.XXXXXXXX")
trap 'rm -rf -- "$fixed"' EXIT
git archive 66fc6eec3 apps/ios/Modules/{DroneTrack,DroneKit,DroneExplore} | tar -x -C "$fixed"
cp "$P/Benchmarks/Capture.swift" "$fixed/$P/Tests/DroneTrackTests/"
"$HOME/.cache/drone-scan/bin/compile" timeout 280 bash -c '
  swift test --package-path "$fixed/$P" --jobs 2 --disable-sandbox --no-parallel \
    --scratch-path "$PWD/.swift-scratch/capture" -c release --filter recordPaths'
