#!/usr/bin/env bash
# One test job in a fresh clone inside a swift:6.2.0 container. Needs no Python there.
#   cloud.sh kit|mission|explore|flights|app|frames-debug|frames-release|frames-app
# Exit 0 is a pass. The frames jobs only write IR into $FRAMES_OUT. Their verdict is frames.py's.
set -euo pipefail
cd "$(dirname "$0")/../.."
export TMPDIR="${TMPDIR:-/tmp}"
swift --version 2>&1 | sed -n '/version/p'
git log -1 --format='%H %s' 2>/dev/null || true
log=$TMPDIR/drone-${1:-none}.log
run() { # <package> <minutes> <swift test arguments...>
  local base=(--package-path "$1" --disable-sandbox --jobs 4 -Xswiftc -use-ld=lld) minutes=$2
  shift 2
  swift build --build-tests "${base[@]}" "$@" > "$log" 2>&1 || { grep -E 'error:|Fatal' "$log" | sort -u | head -30; echo "BUILD FAILED"; exit 1; }
  local code=0
  timeout -k 5 "${minutes}m" swift test --skip-build --no-parallel "${base[@]}" "$@" ${FILTER:+--filter "$FILTER"} > "$log" 2>&1 || code=$?
  grep -aE '✘|Fatal|corrupt|malloc|Test run with|unexpected signal' "$log" | cut -c1-600 | tail -40 || true
  # A crash can hide behind a summary, and a filter that matches nothing also exits with 0.
  grep -aqE 'Test run with [1-9][0-9]* tests?.* passed' "$log" || code=${code/#0/1}
  echo "exit $code"
  exit "$code"
}
ir() { : "${FRAMES_OUT:?a folder the host can read}"; mkdir -p "$FRAMES_OUT"; }
modules=apps/ios/Modules
case "${1:-}" in
  kit) run $modules/DroneKit 20 ;;
  mission) run $modules/DroneMission 5 ;;
  explore) run $modules/DroneExplore 25 ;;
  flights) FILTER='aYesLets|aNoKeeps|TwoMetres|TooNarrow' run $modules/DroneExplore 10 -c release -Xswiftc -enable-testing ;;
  app) run apps/ios/App 25 ;;
  frames-debug | frames-release) ir; tools/drone/check-frames.sh "${1#frames-}" ;;
  frames-app)
    ir
    swift build --package-path apps/ios/App --disable-sandbox --jobs 4 -Xswiftc -use-ld=lld --target DroneSupport > "$log" 2>&1 \
      || { grep -E 'error:' "$log" | head; exit 1; }
    products=$(swift build --package-path apps/ios/App --show-bin-path)
    # A used clone also has the other packages' own .build folders. Their maps would define each module twice.
    mapfile -t maps < <(find "$products" "$modules"/*/Sources -name module.modulemap)
    args=(-frontend -wmo -swift-version 6 -parse-as-library -module-name DroneSupport -I "$products/Modules")
    for map in "${maps[@]}"; do args+=(-Xcc "-fmodule-map-file=$PWD/${map#"$PWD/"}"); done
    swiftc "${args[@]}" -Onone -DDEBUG -emit-ir apps/ios/App/Drone/*.swift -o "$FRAMES_OUT/debug-DroneSupport.ll"
    swiftc "${args[@]}" -O -enable-testing -emit-irgen apps/ios/App/Drone/*.swift -o "$TMPDIR/pre.ll"
    sed -e 's/"target-cpu"="[^"]*"//g;s/"target-features"="[^"]*"//g;s/"tune-cpu"="[^"]*"//g' \
      -e 's/^target datalayout.*/target datalayout = "e-m:o-i64:64-i128:128-n32:64-S128-Fn32"/' \
      -e 's/^target triple.*/target triple = "arm64-apple-ios26.0.0"/' "$TMPDIR/pre.ll" > "$TMPDIR/arm.ll"
    clang -x ir -O0 -S -emit-llvm -Wno-everything -target arm64-apple-ios26.0.0 "$TMPDIR/arm.ll" -o "$FRAMES_OUT/arm-DroneSupport.ll"
    ;;
  *) sed -n '2,4p' "$0"; exit 2 ;;
esac
