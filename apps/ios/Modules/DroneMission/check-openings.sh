#!/usr/bin/env bash
# Run at repo root under the compile wrapper, scratch copy only.
set -eu
out="$HOME/.cache/drone-scan/out/e"
mkdir -p "$out" "$HOME/.cache/drone-scan/tmp"
work=$(mktemp -d "$HOME/.cache/drone-scan/tmp/e-mutate.XXXXXX")
trap 'rm -rf "$work"' EXIT
src=apps/ios/Modules/DroneMission
mkdir "$work/DroneMission"
cp -R "$src"/{Package.swift,Sources,Tests} "$work/DroneMission/"
ln -s "$PWD/apps/ios/Modules/DroneKit" "$work/DroneKit"
test_openings() {
  swift test --package-path "$work/DroneMission" -c release --jobs 2 --disable-sandbox --no-parallel \
    --scratch-path "$work/build" --filter opening
}
file=Sources/DroneMission/Guide.swift
test_openings > "$out/door-baseline" 2>&1
grep -E 'Test run with [1-9][0-9]* tests.*passed' "$out/door-baseline"
for change in no-yes no-picture yes-is-proof; do
  case "$change" in
    no-yes) edit='s/if answer.choice == .scan {/if true {/' ;;
    no-picture) edit='s/view.pictureMs == pictureMs, //' ;;
    yes-is-proof) edit='s/outward: view.outward))/outward: view.outward, state: .entered))/' ;;
  esac
  sed "$edit" "$src/$file" > "$work/DroneMission/$file"
  if cmp -s "$src/$file" "$work/DroneMission/$file"; then echo "Not mutated $change"; exit 1; fi
  if test_openings >"$out/door-$change" 2>&1; then echo "Survived $change"; exit 1; fi
  grep -m1 'Expectation failed' "$out/door-$change" |cut -c1-160
  grep -q 'Expectation failed' "$out/door-$change" || exit 1
  echo "Caught $change"
done
