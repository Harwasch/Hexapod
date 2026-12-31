#!/usr/bin/env bash
# Keep the original truth-piloted comparison independent of guard revisions.
set -euo pipefail
export TMPDIR="$HOME/.cache/drone-scan/tmp" HEAVY_CPUS=4
export TRACK_PATHS="$HOME/.cache/drone-scan/out/c/replay/path"
export P=apps/ios/Modules/DroneTrack
mkdir -p "$TRACK_PATHS"
export fixed
fixed=$(mktemp -d "$TMPDIR/c-sites.XXXXXXXX")
trap 'rm -rf -- "$fixed"' EXIT
git archive 9fc1f3900 apps/ios/Modules/{DroneTrack,DroneKit} | tar -x -C "$fixed"
pilot="$fixed/$P/Tests/DroneTrackTests/Outdoor.swift"
# Preserve every fault, speed, camera movement, collision and landing check.
sed -i -e '/^private func illuminate/,$d' \
  -e 's/_ site: SimulatedWorld.Site)/_ site: SimulatedWorld.Site, high: Bool)/g' \
  -e 's/let points = path(site)/let points = path(site, high: high)/' \
  -e '/^  switch site/i\  if high \&\& site == .property { return [XYZ(0,10,0), XYZ(-28,10,0), XYZ(-28,10,5), XYZ(0,10,5), home] }\n  if high \&\& site == .factory { return [XYZ(1,3,0), XYZ(40,3,0), XYZ(40,3,4), XYZ(0,3,4), home] }' \
  "$pilot"
sed '/^import /d' "$P/Benchmarks/CaptureSites.swift" >> "$pilot"
"$HOME/.cache/drone-scan/bin/compile" timeout 280 bash -c '
  swift test --package-path "$fixed/$P" --jobs 2 --disable-sandbox --no-parallel \
    --scratch-path "$PWD/.swift-scratch/sites" -c release --filter recordSites'
