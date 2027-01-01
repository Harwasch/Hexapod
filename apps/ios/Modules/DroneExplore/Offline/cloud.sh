#!/usr/bin/env bash
# Run in a provisioned Linux CPU checkout with the F environment active.
# This script neither provisions compute nor transfers artifacts.
set -euo pipefail
out=${1:?give a fresh output directory}
stage=${2:?choose build, all, map or real}
here=$(cd "$(dirname "$0")" && pwd)
compile=${COMPILE:-"$HOME/.cache/drone-scan/bin/compile"}
export HEAVY_CPUS=4 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
run_unit() {
  "$compile" timeout -k 5 875 python3 "$here/flight.py" "$out" "$stage" --cloud "$@"
}
case $stage in
  build) run_unit --explorer 005215afa08adec85b571ca8c513501b98854e88 ;;
  all|map|real)
    for n in {1..8}; do
      run_unit --homes "$n" --seconds 750
      python3 "$here/seconds.py" "$out/$stage/homes-$n"
    done ;;
  *) echo "Unknown stage" >&2; exit 2 ;;
esac
