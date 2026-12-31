#!/usr/bin/env bash
# Cloud only, from a fresh pinned checkout with history.
set -euo pipefail
here=apps/ios/Modules/DroneTrack/Benchmarks
export DRONE_READINGS=realistic OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
export TMPDIR="${TMPDIR:-$HOME/.cache/drone-scan/tmp}"
mkdir -p "$TMPDIR"
out=${2:?fresh output directory}
mkdir "$out"
candidate=$(git rev-parse HEAD)
status=0
batch() {
    python3 tools/drone/e2e/batch.py "$1" "$2" --jobs 4 --stall 0.35 --readings realistic \
        --guard 70fe4e803 --simulator 70fe4e803 --explorer 2db0eaff8 --tracker "$3" || status=1
}
case "$1" in
survey)
    batch "$out/ranch" survey:1-4 "$candidate"
    python3 "$here/survey.py" "$out/ranch" 4 --plain || status=1 ;;
doors)
    bash "$here/passages.sh" "$out" 40 101 || status=1
    python3 "$here/passages.py" "$out" --full || status=1 ;;
homes)
    batch "$out/base" home:1-8 70fe4e803
    batch "$out/candidate" home:1-8 "$candidate"
    python3 "$here/homes.py" "$out" || status=1 ;;
*) exit 2 ;;
esac
bash "$here/rooms.sh" "$out/limits" || status=1
exit "$status"
