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
for module in DroneTrack DroneKit DroneMission DroneExplore LiveSplat Capture; do
  ln -s "$PWD/apps/ios/Modules/$module" "$work/$module"
done
cat > "$pkg/Package.swift" <<'SWIFT'
// swift-tools-version: 6.0
import PackageDescription
let package = Package(
  name: "SpinProbe",
  dependencies: ["DroneTrack", "DroneKit", "LiveSplat", "Capture", "DroneExplore"].map { .package(path: "../" + $0) },
  targets: [
    .target(name: "DroneSupport", dependencies: ["DroneTrack", "DroneKit", "LiveSplat", "Capture"]),
    .testTarget(name: "SpinTests", dependencies: [
      "DroneSupport", "DroneTrack", "DroneExplore", "DroneKit", "Capture", "LiveSplat",
      .product(name: "DroneSimulated", package: "DroneKit"),
    ]),
  ])
SWIFT
cp apps/ios/App/Drone/Spin{,Registration,Fit,Pictures}.swift "$src/"
cp apps/ios/App/DroneTests/Spin{,Registration,Picture}Tests.swift tools/drone/phone-scan/{LaunchMap,Sensitivity,Diagnosis,Walk,Native,Pass,Hand,Confirmation,Touches,InspectionAlarm,ReviewPath,ObjectionTests,ReviewTests,SimulatedReviewGate}.swift "$tests/"
# Reuse Site.spin verbatim, including ranch walking views and the six low views.
sim=tools/drone/sim/Sources/ScanSim
sortie=tools/drone/e2e/Sources/Sortie
{
  sed '/^\/\/\/ Independent area/,$d' "$sim/Surface.swift"
  sed -n '/^enum Passage:/,/^  case doorway/p' "$sortie/Paths.swift"
  echo '}'
  sed '/^func emit(/,$d' "$sortie/World.swift"
} > "$tests/Site.swift"
cp "$sim/Stereo.swift" "$sortie/MeasuredSpin.swift" "$sortie/ScanPerson.swift" "$tests/"
swift test --package-path "$pkg" -j 4 --cache-path "$work/cache" --config-path "$work/config" --security-path "$work/security" \
  --disable-sandbox --no-parallel -c release -Xswiftc -enable-testing "$@" | tee "$work/results"
if [[ ${PHONE_SENSITIVITY:-} == 1 ]]; then
  # One line per site, seed, mode and bound. Keep individual observations
  # above so a missing map or a failure can be traced back to the fixture.
  awk '
    $1 == "sensitivity" {
      if (NF != 12 || seen[$2,$3,$4,$5]++) exit 1
      count[$4,$5]++
      for (i=6; i<=12; i++) sum[$4,$5,i] += $i
    }
    END {
      print "mode cm shafts shaft-free all-free inside overlap shaft-overlap below-floor"
      split("native stress recorder", modes)
      for (m=1; m<=3; m++) {
        mode=modes[m]
        for (b=0; b<=10; b+=(b<6 ? 1 : 2)) {
          if (count[mode,b] != 54) exit 1
          printf "%s %d", mode, b
          for (i=6; i<=12; i++) printf " %d", sum[mode,b,i]
          print ""
        }
      }
    }' "$work/results"
  bash tools/drone/phone-scan/closer.sh
fi
