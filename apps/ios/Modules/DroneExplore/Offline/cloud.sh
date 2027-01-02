#!/usr/bin/env bash
# Run in a provisioned Linux CPU checkout with the F environment active.
# This script neither provisions compute nor transfers artifacts.
set -euo pipefail
out=${1:?give a fresh output directory}
stage=${2:-matrix}
here=$(cd "$(dirname "$0")" && pwd)
compile=${COMPILE:-"$HOME/.cache/drone-scan/bin/compile"}
export HEAVY_CPUS=4 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
run_unit() {
  "$compile" timeout -k 5 875 python3 "$here/flight.py" "$out" "$@" --cloud
}
build() {
  run_unit build --explorer "$(git rev-parse HEAD)"
}
pair() {
  local arm=$1
  shift
  if (( $# == 0 )); then set -- before baseline; fi
  for n in "${homes[@]}"; do
    for version in "$@"; do
      run_unit "$arm" --version "$version" --homes "$n" --seconds 750
      python3 "$here/seconds.py" "$out/$version/$arm/homes-$n"
    done
  done
}
homes=({1..8})
case $stage in
  room7)
    # Package tests and both static projections on the first failing home.
    "$compile" timeout -k 5 875 env DRONE_PROJECT_HOME=2 DRONE_DETAIL_BATCH=0 \
      "$here/compare.sh" --filter . --skip 'compareRoomTours|residualBySurface'
    build
    export SORTIE_MASK_CACHE="$(realpath "$out")/.reachable-v1"
    homes=(2 6 7 1 3 4 5 8)
    pair all surface finish
    "$compile" timeout -k 5 875 python3 "$here/detail_report.py" "$out" --pairs ;;
  build) build ;;
  all|map|map,pose|mappose|distance|pose|real) pair "$stage" ;;
  room6)
    build
    pair all after surface finish
    "$compile" timeout -k 5 875 python3 "$here/detail_report.py" "$out" ;;
  room5)
    build
    pair all after surface
    python3 "$here/detail_report.py" "$out" ;;
  room4)
    build
    # Re-establish which surfaces the original planner leaves behind.
    pair all before baseline after
    pair real baseline after
    "$compile" timeout -k 5 875 python3 "$here/report.py" "$out"
    "$compile" timeout -k 5 875 python3 "$here/evidence.py" "$out" ;;
  matrix)
    build
    for arm in all distance map,pose real mappose pose map; do pair "$arm"; done
    # The 10 cm/s real arm above is also the reference for these controls.
    for n in {1..8}; do
      for speed in 0 5 20; do
        run_unit real --version baseline --hold-cm "$speed" --homes "$n" --seconds 750
      done
    done
    run_unit real --version before --land-person none --homes 1 --seconds 120
    "$compile" timeout -k 5 875 python3 "$here/report.py" "$out" ;;
  *) echo "Unknown stage" >&2; exit 2 ;;
esac
