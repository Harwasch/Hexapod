#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
export TMPDIR="${TMPDIR:-$HOME/.cache/live-reality-tools/tmp}"
mkdir -p "$TMPDIR"
state="${LIVE_STATE:-$TMPDIR/scene-room}"
mkdir "$state"
.venv/bin/python -m scripts.stack "$state" "$@" >"$state/stack.log" 2>&1 </dev/null &
echo "$!" >"$state/pid"
for _ in {1..300}; do
  if test -s "$state/ready"; then cat "$state/ready"; exit 0; fi
  kill -0 "$!" 2>/dev/null || break
  sleep .1
done
echo "Scene startup failed. See $state/stack.log" >&2
touch "$state/stop"
exit 1
