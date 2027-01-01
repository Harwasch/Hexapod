#!/usr/bin/env bash
# Run from this checkout, inside the shared compile slot. Keep the oracle
# and scorer out of ordinary builds. Stage only in a fresh test directory.
set -euo pipefail
cd "$(dirname "$0")/.."
ref=99dbb2681e770da54f203e631126b879e981f05c
sources=tools/drone/e2e/Sources/Sortie
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
for package in DroneKit DroneMission DroneExplore; do
  mkdir "$work/$package"
  cp -R "../$package"/{Package.swift,Sources,Tests} "$work/$package/"
done
# f66b93ba7 consumes a companion DepthView field from the shared contract.
# Apply only its declaration, to the ephemeral copy, if still absent.
seam=1d917cd543bd0393d1b643bd4c20fe8cf68c97c5
if ! grep -q 'var possibleObstacles:' "$work/DroneKit/Sources/DroneKit/Seams.swift"; then
  git diff "$seam^" "$seam" -- ../DroneKit/Sources/DroneKit/Seams.swift |
    (cd "$work" && git apply -p4 -)
fi
tmp="$work/DroneExplore/Tests/DroneExploreTests"
# Only the planner and permission flood. No pilot or alternative guard.
git show "$ref:$sources/Tour.swift" | sed '/^  func wish(/,$d' > "$tmp/Tour.swift"
echo '}' >> "$tmp/Tour.swift"
{
  printf 'import DroneKit\nimport DroneSimulated\nimport Foundation\nenum RoomCoverage {\n'
  git show "$ref:$sources/RoomCoverage.swift" | sed -n '/^  static func flood(/,$p'
} > "$tmp/RoomCoverage.swift"
judge=1a3f8be62f84b2aed1e2a82bf231fe8dc1120672
for name in Surface Footprint Reachability; do
  git show "$judge:tools/drone/sim/Sources/ScanSim/$name.swift" > "$tmp/$name.swift"
done
for name in LegalViews ReachScore ReachMask PairBlur; do
  git show "$judge:$sources/$name.swift" > "$tmp/$name.swift"
done
python3 -B Offline/index.py "$tmp/LegalViews.swift"
cp Offline/{Compare,Residual,Detail,Finish}.swift "$tmp/"
if (( $# == 0 )); then set -- --filter RoomTourTests; fi
swift build --build-tests --package-path "$work/DroneExplore" \
  -c release -j 4 -Xswiftc -enable-testing
export SWIFT_DETERMINISTIC_HASHING=1
test_binary="$work/DroneExplore/.build/release/DroneExplorePackageTests.xctest"
if [[ ${DRONE_DETAIL_BATCH:-0} == 1 ]]; then
  # Bound concurrency and preserve each projection if one scene is expensive.
  stdbuf -oL "$test_binary" --testing-library swift-testing --no-parallel --skip detailBySurface "$@"
  export test_binary
  printf '%s\n' 3 5 1 2 4 6 7 8 | xargs -n1 -P3 bash -ec '
    DRONE_PROJECT_HOME="$1" timeout -k 3 400 stdbuf -oL "$test_binary" --testing-library swift-testing --no-parallel --filter detailBySurface
  ' project
else
  stdbuf -oL "$test_binary" --testing-library swift-testing --no-parallel "$@"
fi
