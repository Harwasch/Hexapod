#!/usr/bin/env bash
# From repo root, inside the drone compile queue. Keep the optics simulator
# and reference flight paths entirely outside the phone's dependency graph.
set -eu
p=apps/ios/Modules/DroneTrack
f=tools/drone/e2e/Sources
scratch="$PWD/.swift-scratch/DroneTrack"
work=$(mktemp -d "${TMPDIR:?}/doorway.XXXXXXXX")
trap 'rm -r -- "$work"' EXIT
swift test --package-path "$p" --jobs 2 --disable-sandbox --no-parallel \
    --scratch-path "$scratch" -c release --filter opticalDepth
cat >"$work/module.modulemap" <<MAP
module COptics { header "$PWD/$f/COptics/include/COptics.h" export * }
MAP
clang++ -O2 -std=c++17 -c "$f/COptics/Sensor.cpp" -I "$f/COptics/include" -o "$work/optics.o"
# Use F's definitions verbatim without linking the command line controller.
sed -e '/var site: Site/d' -e '/^private struct Control/,$d' "$f/Sortie/Paths.swift" >"$work/Path.swift"
sed -n '/^struct LinkBudget:/,/^}/p' "$f/Sortie/Loss.swift" >>"$work/Path.swift"
sed '/^private struct SurveyFrame/,$d' "$f/Sortie/Survey.swift" > "$work/Survey.swift"
sed '/^private func replayPad/,$d; /import Testing/d' "$p/Tests/DroneTrackTests/Pad.swift" >"$work/Spin.swift"
r="$scratch/release"
swiftc -module-cache-path "$work/cache" -O -j 2 -parse-as-library -I "$work" -I "$r/Modules" -I "$r/CTracking.build" \
    "$work"/{Path,Spin,Survey}.swift "$f/Sortie/Optics.swift" "$p/Benchmarks/Passages.swift" "$p/Benchmarks/TimingReplay.swift" "$p/Benchmarks/Readings.swift" "$p/Benchmarks/Level.swift" "$p/Benchmarks/Ranch.swift" "$p/Benchmarks/Cuts.swift" \
    "$r"/{CTracking,DroneKit,DroneTrack,DroneSimulated}.build/*.o "$work/optics.o" \
    -Xlinker -lstdc++ -o "$work/passages"
if [[ $1 == --readings ]]; then
    for name in optics ranch; do gzip -cd "$p/Benchmarks/Inputs/$name.jsonl.gz" >"$2/$name.jsonl"; done
fi
if [[ $1 == --ranch || $1 == --cuts ]]; then
  for mode in "${@:4}"; do "$work/passages" "$1" "$2" "$3" "$mode"; done
else
  "$work/passages" "$@"
fi
