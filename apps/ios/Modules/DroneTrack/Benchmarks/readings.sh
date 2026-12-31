#!/usr/bin/env bash
# From the repo root. Swift 6.2, Python with av and numpy.
set -eu
out=${1:?supply a fresh directory}
p=apps/ios/Modules/DroneTrack
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export TMPDIR=${TMPDIR:-"$HOME/.cache/drone-scan/tmp"}
mkdir -p "$TMPDIR"
mkdir "$out"
rc=0
bash "$p/Benchmarks/passages.sh" --readings "$out" || rc=1
python3 "$p/Benchmarks/readings.py" "$out" || rc=1
exit "$rc"
