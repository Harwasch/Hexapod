#!/usr/bin/env bash
# Independent measured-phone replay. Stage the registration and the volume
# that understands its launch-local error, never import simulator truth into G.
set -euo pipefail
root=$(git rev-parse --show-toplevel)
cd "$root"
offline=$root/apps/ios/Modules/DroneExplore/Offline
phone=59dd39546c29d7f3171c9b59ced7628a34a3f9ad
oracle=99dbb2681e770da54f203e631126b879e981f05c
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
sortie=tools/drone/e2e/Sources/Sortie
sim=tools/drone/sim/Sources/ScanSim
git archive "$phone" apps/ios/Modules/{DroneTrack,DroneKit,DroneMission,DroneExplore,LiveSplat,Capture} \
  apps/ios/App/Drone "$sim" "$sortie" tools/drone/phone-scan/run.sh | tar -x -C "$work"
cp "$offline"/../Sources/DroneExplore/{RoomRoute,RoomSketch,RoomTour,PicturePrice,RoomOverview}.swift \
  "$work/apps/ios/Modules/DroneExplore/Sources/DroneExplore/"
git show "$oracle:$sortie/Tour.swift" | sed '/^  func wish(/,$d' > "$work/Tour.swift"
echo '}' >> "$work/Tour.swift"
{
  printf 'import DroneKit\nimport DroneSimulated\nimport Foundation\nenum RoomCoverage {\n'
  git show "$oracle:$sortie/RoomCoverage.swift" | sed -n '/^  static func flood(/,$p'
} > "$work/RoomCoverage.swift"
cd "$work"
# Reuse the probe's temporary package and adapters, with only this experiment.
sed -e '/^cp apps\/ios\/App\/DroneTests/d' -e '/^swift test/,$d' \
  -e '/^  sed .*Independent area/d' tools/drone/phone-scan/run.sh > replay
cat >> replay <<'REPLAY'
cp "$sim"/{Surface,Reachability,Footprint}.swift Tour.swift RoomCoverage.swift "$offline"/{Compare,ScanHoles}.swift "$tests/"
SWIFT_DETERMINISTIC_HASHING=1 swift test --package-path "$pkg" -j 4 \
  --cache-path "$work/cache" --config-path "$work/config" --security-path "$work/security" \
  --disable-sandbox --no-parallel -c release -Xswiftc -enable-testing -Xswiftc -DSCAN_PROBE
REPLAY
export offline
bash replay
