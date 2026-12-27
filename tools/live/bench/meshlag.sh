#!/usr/bin/env bash
# Mesh piece save lag and storage on the simulated phone: run the local stack for
# N seconds (default 60) and summarise the build-up worker's mesh_saved lines plus
# the mesh revisions and preview bytes the scene stored, per minute.
# Reproduce: HEAVY_CPUS=4 heavy tools/live/bench/meshlag.sh 60
# Needs psql on PATH or PSQL, and LIVE_DEV_PG pointing at the dev PostGIS.
set -euo pipefail
cd "$(dirname "$0")/.."
export TMPDIR="${TMPDIR:-$HOME/.cache/live-reality-tools/tmp}"
export LIVE_STATE="$TMPDIR/room-meshlag-$$"
log="$TMPDIR/meshlag-$$.log"
seconds="${1:-60}"
pg="${LIVE_DEV_PG:-postgresql://postgres@127.0.0.1:55441/}"
db="${LIVE_DEV_DB:-twin_live_dev${E2E_PORT:+_$E2E_PORT}}"
scene=$(scripts/dev-up.sh --synthetic --sim | python3 -c 'import json,sys; print(json.load(sys.stdin)["scene"])')
sleep "$seconds"
storage=$("${PSQL:-psql}" "$pg$db" -tAc "SELECT count(*), coalesce(sum(length(p.content)), 0)
  FROM scene_elements e JOIN scene_previews p ON p.scene_id = e.scene_id AND p.version = e.version
  WHERE e.scene_id = '$scene' AND e.id LIKE 'mesh:%'")
cp "$LIVE_STATE/stack.log" "$log"
scripts/dev-down.sh
python3 - "$log" "$seconds" "$storage" <<'PY'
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
revisions, size = map(int, sys.argv[3].split("|"))
minutes = float(sys.argv[2]) / 60
print(json.dumps({
    "p50": pick(0.5), "p95": pick(0.95), "max": max(lags, default=None),
    "revisionsPerMin": round(revisions / minutes), "kbPerMin": round(size / 1024 / minutes),
}))
PY
