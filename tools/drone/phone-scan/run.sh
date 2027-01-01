#!/usr/bin/env bash
# Run from the root under bin/compile. A temporary Swift package keeps
# the flight loop and all Apple-only adapters out of the measurement.
set -euo pipefail
work=$(mktemp -d "${TMPDIR:-/tmp}/phone-scan.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
export CLANG_MODULE_CACHE_PATH="$work/clang" SWIFTPM_MODULECACHE_OVERRIDE="$work/module-cache"
pkg=$work/package
src=$pkg/Sources/DroneSupport
tests=$pkg/Tests/SpinTests
mkdir -p "$src" "$tests"
for module in DroneKit DroneMission DroneExplore LiveSplat Capture; do
  ln -s "$PWD/apps/ios/Modules/$module" "$work/$module"
done
cat > "$pkg/Package.swift" <<'SWIFT'
// swift-tools-version: 6.0
import PackageDescription
let package = Package(
  name: "SpinProbe",
  dependencies: ["DroneKit", "LiveSplat", "Capture", "DroneExplore"].map { .package(path: "../" + $0) },
  targets: [
    .target(name: "DroneSupport", dependencies: ["DroneKit", "LiveSplat", "Capture"]),
    .testTarget(name: "SpinTests", dependencies: [
      "DroneSupport", "DroneExplore", "DroneKit", "Capture", "LiveSplat",
      .product(name: "DroneSimulated", package: "DroneKit"),
    ]),
  ])
SWIFT
cp apps/ios/App/Drone/Spin{,Registration}.swift "$src/"
cp apps/ios/App/DroneTests/Spin{,Registration}Tests.swift tools/drone/phone-scan/LaunchMap.swift "$tests/"
# Reuse Site.spin verbatim, including ranch walking views and the six low views.
sim=tools/drone/sim/Sources/ScanSim
sortie=tools/drone/e2e/Sources/Sortie
{
  sed '/^\/\/\/ Independent area/,$d' "$sim/Surface.swift"
  sed -n '/^enum Passage:/,/^  case doorway/p' "$sortie/Paths.swift"
  echo '}'
  sed '/^func emit(/,$d' "$sortie/World.swift"
} > "$tests/Site.swift"
cp "$sim/Stereo.swift" "$sortie/MeasuredSpin.swift" "$tests/"
swift test --package-path "$pkg" -j 4 --cache-path "$work/cache" --config-path "$work/config" --security-path "$work/security" \
  --disable-sandbox --no-parallel -c release -Xswiftc -enable-testing
