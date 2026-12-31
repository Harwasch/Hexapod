#!/usr/bin/env bash
# From the repository root. Each batch releases the shared slot.
set -eu
export TMPDIR="$HOME/.cache/drone-scan/tmp" HEAVY_CPUS=4
export P=apps/ios/Modules/DroneTrack
export OUT="$HOME/.cache/drone-scan/out/c"
export R="$OUT/replay"
export TRACK_PATHS="$R/path"
mkdir -p "$R"/{full,timing,logs}
if [[ ${1:-} != --batch ]]; then
  rc=0
  for batch in "$@"; do
    "$HOME/.cache/drone-scan/bin/compile" timeout 280 bash "$0" --batch "$batch" \
      > "$R/logs/final-$batch" 2>&1 || rc=1
    tail -4 "$R/logs/final-$batch"
  done
  exit "$rc"
fi

args=(swift test --package-path "$P" --jobs 2 --disable-sandbox --no-parallel -c release)
scratch="$PWD/.swift-scratch"
if [[ $2 == asan ]]; then
  ASAN_OPTIONS=detect_leaks=0 "${args[@]}" --scratch-path "$scratch/asan" --sanitize address
  exit
fi
args+=(--scratch-path "$scratch/DroneTrack")
case "$2" in
  suite) TRACK_TUM="$OUT/tum.bin" TRACK_OUT="$R/full" "${args[@]}" ;;
  wide01|wide23) mkdir -p "$R/wide"; WIDE_OUT="$R/wide" SEEDS="${2:4:1},${2:5:1}" taskset -c 2 "${args[@]}" --filter wideSeeds ;;
  pad) PAD_OUT="$OUT/r5" "${args[@]}" --filter "ninthPad|padArc" ;;
  outdoor) OUTDOOR_OUT="$R/full" taskset -c 2 "${args[@]}" --filter outdoor ;;
  time) LONG_OUT="$R/timing" LIMIT=700 HOMES=6 taskset -c 2 "${args[@]}" --filter longFlights ;;
  6|125|0347) LONG_OUT="$R/full" HOMES="$2" "${args[@]}" --filter longFlights ;;
  *) exit 2 ;;
esac
