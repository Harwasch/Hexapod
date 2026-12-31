#!/usr/bin/env bash
# Identical delivered luma, clocks, telemetry, spin and scorer for both engines.
set -euo pipefail
p=apps/ios/Modules/DroneTrack
f=tools/drone/e2e/Sources
scratch="$PWD/.swift-scratch/DroneTrack"
work=$(mktemp -d "${TMPDIR:?}/paired.XXXXXXXX")
trap 'rm -r -- "$work"' EXIT
out=${1:?output directory}
mkdir -p "$out" "$work/old" "$work/sensor"
swift test --package-path "$p" --jobs 2 --disable-sandbox --no-parallel \
    --scratch-path "$scratch" -c release --filter opticalDepth
r="$scratch/release"
git archive "70fe4e803:$p/Sources" | tar -x -C "$work/old"
echo "module CTracking { umbrella \"$work/old/CTracking/include\" export * }" >"$work/old/module.modulemap"
echo "module COptics { header \"$PWD/$f/COptics/include/COptics.h\" export * }" >"$work/sensor/module.modulemap"
clang++ -O2 -std=c++17 -c "$f/COptics/Sensor.cpp" -I "$f/COptics/include" -o "$work/optics.o"
for file in "$work/old/CTracking/"*.cpp; do
    clang++ -O2 -std=c++17 -c "$file" -I "$work/old/CTracking/include" -o "$work/old/$(basename "$file").o"
done
swiftc -module-cache-path "$work/cache" -O -j 2 -whole-module-optimization -parse-as-library -enable-testing \
    -module-name DroneTrack -I "$work/old" -I "$r/Modules" -emit-object -emit-module \
    -emit-module-path "$work/old/DroneTrack.swiftmodule" "$work/old/DroneTrack/"*.swift -o "$work/old/DroneTrack.o"
sed '/^enum Passage/,$d' "$f/Sortie/Paths.swift" >"$work/Input.swift"
sed -n '/^struct LinkBudget:/,/^}/p' "$f/Sortie/Loss.swift" >>"$work/Input.swift"
sed -n '/^final class Codec {/,/^}/p' "$p/Benchmarks/TimingReplay.swift" >>"$work/Input.swift"
sed '/^private func replayPad/,$d; /import Testing/d' "$p/Tests/DroneTrackTests/Pad.swift" >"$work/Spin.swift"
sed '/^@main/,$d' "$p/Benchmarks/Passages.swift" >"$work/Types.swift"
for name in old current; do
    args=(-I "$work/old" "$work/old/"*.o)
    if [[ $name == current ]]; then
        args=(-D CURRENT -I "$r/CTracking.build" "$r"/{DroneTrack,CTracking}.build/*.o)
    fi
    swiftc -module-cache-path "$work/cache" -O -j 2 -parse-as-library "${args[@]}" -I "$work/sensor" -I "$r/Modules" \
        "$work"/{Input,Spin,Types}.swift "$f/Sortie/Optics.swift" "$p/Benchmarks/Rooms.swift" \
        "$r"/{DroneKit,DroneSimulated}.build/*.o "$work/optics.o" -Xlinker -lstdc++ -o "$work/$name-bin"
    echo "seed,i,band,lock,error,bound,delta,radius,speed,visual,exposure,clock,floor,fixed,precise,innovation" > "$out/$name.csv"
    for seed in 1 3 5 7; do
        "$work/$name-bin" "$out" "$name" "$seed"
        cat "$out/$name-$seed.csv" >> "$out/$name.csv"
    done
done
python3 "$p/Benchmarks/rooms.py" "$out"
