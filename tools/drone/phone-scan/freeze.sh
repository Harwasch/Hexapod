#!/usr/bin/env bash
# Freeze the earlier map's free-origin filter, including airframe and recorded bounds.
set -euo pipefail
: "${PHONE_TOUCH:?path containing fl/ and fl2/}" "${PHONE_ORIGINS:?output for frozen origins}"
work=$(mktemp -d "${TMPDIR:-/tmp}/frozen.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
git archive 165ab6ec4 apps/ios/Modules/{DroneKit,DroneMission,DroneExplore} | tar -x -C "$work"
pkg="$work/apps/ios/Modules/DroneExplore"
cp tools/drone/phone-scan/Touches.swift "$pkg/Tests/DroneExploreTests/"
mkdir -p "$PHONE_ORIGINS"
swift test --package-path "$pkg" --disable-sandbox -j 4 --no-parallel -c release -Xswiftc -DFROZEN --filter fixedTouches
