#!/usr/bin/env bash
# Cloud checkout with history, Swift 6.2, numpy, av, pillow. From repository root.
set -eu
root=${1:?supply a fresh output folder}
count=${2:?supply 4 or 20}
case "$count" in 4|20) ;; *) exit 2 ;; esac
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 DRONE_READINGS=realistic
rc=0
python3 tools/drone/e2e/batch.py "$root" "survey:1-$count" --jobs 4 \
    --readings realistic --gps || rc=1
python3 apps/ios/Modules/DroneTrack/Benchmarks/survey.py "$root" "$count" || rc=1
export TMPDIR="${TMPDIR:-$HOME/.cache/drone-scan/tmp}"
mkdir -p "$TMPDIR"
bash apps/ios/Modules/DroneTrack/Benchmarks/rooms.sh "$root/limits" || rc=1
exit "$rc"
