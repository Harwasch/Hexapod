#!/usr/bin/env bash
# Run through the project compile queue. Emit whole-module IR one target at a time.
# With FRAMES_OUT set, only write the IR there for a machine that has Python to check.
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d "${TMPDIR:?}/drone-frames.XXXXXXXX")
trap 'rm -r -- "$work"' EXIT
echo "module CTracking { umbrella \"$PWD/apps/ios/Modules/DroneTrack/Sources/CTracking/include\" export * }" > "$work/module.modulemap"
plugins=$(dirname "$(command -v swiftc)")/../lib/swift/host/plugins
failed=0
if (( $# == 0 )); then set -- debug release; fi
for config in "$@"; do
  case "$config" in
    debug) flags=(-Onone -DDEBUG) ;;
    release) flags=(-O) ;;
    *) exit 2 ;;
  esac
  dir=$work/$config
  mkdir "$dir"
  for pkg in DroneKit DroneMission DroneExplore DroneTrack ScanSim; do
    base=apps/ios/Modules/$pkg
    if [[ $pkg == ScanSim ]]; then base=tools/drone/sim; fi
    for folder in "$base"/Sources/* "$base"/Tests/*; do
      module=${folder##*/}
      [[ $module == CTracking ]] && continue
      if [[ $module == Simulated ]]; then module=DroneSimulated; fi
      mapfile -t files < <(find "$folder" -name '*.swift' | sort)
      args=(-frontend -module-cache-path "$work/modules" -plugin-path "$plugins" -swift-version 6 -package-name "$pkg" -wmo -enable-testing -parse-as-library -DSWIFT_PACKAGE
        "${flags[@]}" -module-name "$module" -I "$dir" -I "$work" "${files[@]}")
      if [[ $folder == */Sources/* ]]; then
        swiftc "${args[@]}" -emit-module -o "$dir/$module.swiftmodule"
      fi
      if [[ $config == debug ]]; then
        swiftc "${args[@]}" -emit-ir -o "$dir/debug-$module.ll"
      else
        # Capture Swift's optimized SIL before LLVM strips the frame types.
        # Lower coroutines with clang, as in the phone reproducer. This exercises
        # both layouts on Linux without requiring an Apple SDK.
        swiftc "${args[@]}" -emit-irgen -o "$work/pre.ll"
        clang -x ir -O0 -S -emit-llvm "$work/pre.ll" -o "$dir/release-$module.ll"
        sed -e 's/"target-cpu"="[^"]*"//g;s/"target-features"="[^"]*"//g;s/"tune-cpu"="[^"]*"//g' \
          -e 's/^target datalayout.*/target datalayout = "e-m:o-i64:64-i128:128-n32:64-S128-Fn32"/' \
          -e 's/^target triple.*/target triple = "arm64-apple-ios26.0.0"/' "$work/pre.ll" > "$work/arm.ll"
        clang -x ir -O0 -S -emit-llvm -target arm64-apple-ios26.0.0 "$work/arm.ll" -o "$dir/arm-$module.ll"
      fi
    done
  done
  if [[ -n "${FRAMES_OUT:-}" ]]; then
    mkdir -p "$FRAMES_OUT"
    mv "$dir"/*.ll "$FRAMES_OUT/"
    continue
  fi
  python3 tools/drone/frames.py "$dir/$config-"*.ll || failed=1
  if [[ $config == release ]]; then
    python3 tools/drone/frames.py "$dir/arm-"*.ll || failed=1
  fi
done
exit "$failed"
