#!/usr/bin/env bash
# From the repository root with TMPDIR set. No simulator or phone frameworks.
set -euo pipefail
p=apps/ios/Modules/DroneTrack
d=$p/Sources/CTracking
work=$(mktemp -d "${TMPDIR:?}/known-room.XXXXXXXX")
trap 'rm -r -- "$work"' EXIT
clang++ -std=c++17 -O2 -I "$d" -I "$d/include" "$p/Benchmarks/KnownRoom.cpp" -o "$work/room"
"$work/room"
