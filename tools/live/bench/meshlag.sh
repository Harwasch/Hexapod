#!/usr/bin/env bash
# Mesh piece save lag on the simulated phone: run the local stack for N seconds
# (default 60) and summarise the build-up worker's mesh_saved lines.
# Reproduce: HEAVY_CPUS=4 heavy tools/live/bench/meshlag.sh 60
set -euo pipefail
cd "$(dirname "$0")/.."
export TMPDIR="${TMPDIR:-$HOME/.cache/live-reality-tools/tmp}"
export LIVE_STATE="$TMPDIR/room-meshlag-$$"
log="$TMPDIR/meshlag-$$.log"
scripts/dev-up.sh --synthetic --sim >/dev/null
sleep "${1:-60}"
cp "$LIVE_STATE/stack.log" "$log"
scripts/dev-down.sh
python3 - "$log" <<'PY'
import json
import sys

lags = []
for line in open(sys.argv[1]):
    if line.startswith('{"event": "mesh_saved"'):
        lag = json.loads(line)["lagMs"]
        if lag is not None:
            lags.append(lag)
lags.sort()
pick = lambda f: lags[min(len(lags) - 1, int(len(lags) * f))] if lags else None
print(json.dumps({"pieces": len(lags), "p50": pick(0.5), "p95": pick(0.95), "max": max(lags, default=None)}))
PY
