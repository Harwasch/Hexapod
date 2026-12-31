#!/usr/bin/env bash
# Use a fresh cache per simulator or codec revision. Simulated only.
set -eu
p=apps/ios/Modules/DroneTrack
cache=${1:?cache directory}
out=${2:?result directory}
shift 2
mkdir -p "$cache" "$out"
if [ ! -f "$cache/ranch.jsonl" ]; then
  gzip -dc "$p/Benchmarks/Inputs/ranch.jsonl.gz" > "$cache/ranch.jsonl"
fi
if [ "$#" = 0 ]; then set -- survey down level low slow overlap; fi
if [[ ${AUDIT_ONLY:-0} != 1 ]]; then
  bash "$p/Benchmarks/passages.sh" --ranch "$cache" "$out" "$@"
fi
if [[ ${AUDIT:-1} = 1 ]]; then
  root="$p/Sources/CTracking"
  clang++ -O2 -std=c++17 -I "$root" -I "$root/include" "$p/Benchmarks/Visibility.cpp" -o "$out/visibility"
  python3 "$p/Benchmarks/ranch.py" "$cache" "$out" "$@"
fi
