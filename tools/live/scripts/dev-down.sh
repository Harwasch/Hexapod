#!/usr/bin/env bash
set -euo pipefail
state="${LIVE_STATE:-${TMPDIR:-$HOME/.cache/live-reality-tools/tmp}/scene-room}"
test -f "$state/pid" || exit 0
touch "$state/stop"
for _ in {1..120}; do
  test -f "$state/stopped" && break
  sleep .1
done
test -f "$state/stopped" || exit 1
rm -f "$state"/{ready,ready.tmp,stopped,stop,pid,stack.log,go2rtc.json,cameras.json,room*.png,room*.mp4,truth.json,play,refine-*.sqlite}
rmdir "$state"
