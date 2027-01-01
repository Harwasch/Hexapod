#!/usr/bin/env bash
# From the repository root, under bin/compile. No phone, network, or captured data.
set -euo pipefail
D="$HOME/.cache/drone-scan"
export TMPDIR="$D/tmp" THIN="$D/out/e/thin"
mkdir -p "$TMPDIR" "$THIN"
here="$PWD/tools/live/thin"
ios="$PWD/apps/ios"
work=$(mktemp -d "$TMPDIR/thin.XXXXXXXX")
trap 'find "$work" -depth -delete' EXIT
pkg="$work/DroneExplore"
tests="$pkg/Tests/DroneExploreTests"
mkdir -p "$tests"
for module in DroneKit DroneMission LiveSplat Capture; do
  ln -s "$ios/Modules/$module" "$work/$module"
done
cp -R "$ios/Modules/DroneExplore/Sources" "$pkg/"
sed -e 's@dependencies: \[.package(path: "../DroneKit")@dependencies: [.package(path: "../Capture"), .package(path: "../LiveSplat"), .package(path: "../DroneKit")@' \
    -e 's/"DroneExplore", .product/"DroneExplore", "Capture", "LiveSplat", .product/' \
    "$ios/Modules/DroneExplore/Package.swift" > "$pkg/Package.swift"
cp "$ios/App/Drone/Spin.swift" "$ios/App/Support/AreaMesh.swift" "$here/Thin.swift" "$tests/"
# Extract just the portable camera transform from two app files with unrelated UI dependencies.
{
  echo 'import Capture'
  sed -n '/^struct MeshPose:/,/^}/p' "$ios/App/Support/MeshObservation.swift"
  sed -n '/^extension MeshPose {/,/^}/p' "$ios/App/Support/ModelSurvey.swift"
} > "$tests/MeshPose.swift"
tracker="$ios/Modules/DroneTrack/Sources/CTracking"
if [[ ${1:-} != check ]]; then
  g++ -std=c++17 -O3 -Wall -Wextra -pthread -I"$tracker" -I"$tracker/include" "$here/camera.cpp" -o "$work/camera"
  "$work/camera" "$work" "${1:-8}"
  export RECORDS="$work"
fi
swift test --package-path "$pkg" --jobs 2 --disable-sandbox --no-parallel \
  --scratch-path "$work/build" -c release --filter thin
if [[ -n ${RECORDS:-} ]]; then
  python3 "$here/report.py" "$THIN/trials.csv" "${1:-8}"
fi
