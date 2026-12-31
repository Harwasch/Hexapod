#!/usr/bin/env bash
# In a fresh cloud checkout with Swift 6.2, Python, numpy and av.
# Local runs must use compile and --smoke. Requires baseline history, no network.
set -euo pipefail
p=apps/ios/Modules/DroneTrack
export TMPDIR=${TMPDIR:-"$HOME/.cache/drone-scan/tmp"}
out=${1:?supply a new output directory}
mkdir -p "$TMPDIR" "$out"
out=$(cd "$out" && pwd)
mkdir "$out/input" "$out/wide"
for f in "$p"/Benchmarks/Inputs/*.gz; do
    name=$(basename "$f" .gz)
    gzip -cd "$f" >"$out/input/$name"
done
result=0
bash "$p/Benchmarks/known.sh" || result=1
if [[ ${2:-} == --smoke ]]; then
    exec bash "$p/Benchmarks/passages.sh" --timing "$out" --smoke
fi
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
bash "$p/Benchmarks/passages.sh" --timing "$out" || result=1
TRACK_PATHS="$out/input" WIDE_OUT="$out/wide" SEEDS=0,1,2,3 swift test \
    --package-path "$p" --jobs 2 --disable-sandbox --no-parallel \
    --scratch-path "$PWD/.swift-scratch/DroneTrack" -c release --filter wideSeeds || result=1
python3 "$p/Benchmarks/validate.py" "$out" || result=1
bash "$p/Benchmarks/rooms.sh" "$out/limits" || result=1
exit "$result"
