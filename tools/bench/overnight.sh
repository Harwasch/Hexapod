#!/usr/bin/env bash
# One repeatable measurement of the system on this machine, written as JSON.
#
#   bash tools/bench/overnight.sh baseline   # -> tools/bench/results/baseline.json
#   bash tools/bench/overnight.sh after      # -> tools/bench/results/after.json
#   bash tools/bench/overnight.sh after --quality   # then tools/bench/quality.sh (photo
#                                              # PSNR/LPIPS, Fast time, agent, upload; ~10 min)
#
# Steps (about 5 min on HGeekom; heavy steps through `heavy` at 4 cores / 8 GB):
#   1. production build + check-bundle: scene.html JS/CSS raw and gzip
#   2. Office place (local read-only copy, 5 runs) on `vite preview` of that build: interactive,
#      first mesh/photo/splats, settled, TTI, heap after load, fps over a 10 s orbit
#   3. scene-buildup.spec four times (cold, then warm): first photo and first splat ms
#   4. mesh piece save lag and time to first mesh, from step 3's database
#   5. scene-live.spec with SCENE_BENCH=1: pose and mesh latency p50/p95 per preset
#   6. API p50/p95 over 200 requests per main route, against step 3's database
# Everything runs against a throwaway PostGIS this script starts on BENCH_PG_PORT.
set -euo pipefail
label="${1:?usage: overnight.sh baseline|after [--quality]}"
quality="${2:-}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"
export TMPDIR="${TMPDIR:-$HOME/.cache/overnight-baseline}"
export HEAVY_CPUS="${HEAVY_CPUS:-4}" HEAVY_MEM="${HEAVY_MEM:-8G}"
port="${E2E_PORT:-5310}"
pg_port="${BENCH_PG_PORT:-55460}"
pg_bin="${PG_BIN:-$HOME/.cache/landing-pg-env/bin}"
out="$TMPDIR/bench-$label"
api_py="$root/apps/api/.venv/bin/python"
rm -rf "$out"
mkdir -p "$out" "$root/tools/bench/results"
log() { echo "[$(date -u +%T)] $*" >&2; }
load() { uptime >"$out/uptime-$1.txt"; }
load start

# Throwaway PostGIS, data under TMPDIR.
pg="$TMPDIR/pg"
mkdir -p "$TMPDIR/pgsock"
test -d "$pg" || "$pg_bin/initdb" -D "$pg" -U postgres --auth=trust >"$out/initdb.log"
"$pg_bin/pg_ctl" -D "$pg" status >/dev/null 2>&1 ||
  "$pg_bin/pg_ctl" -D "$pg" -l "$TMPDIR/pg.log" -w \
    -o "-p $pg_port -k $TMPDIR/pgsock -c listen_addresses=127.0.0.1" start >/dev/null
preview=""
cleanup() {
  test -n "$preview" && kill "$preview" 2>/dev/null || true
  "$pg_bin/pg_ctl" -D "$pg" -m fast stop >/dev/null 2>&1 || true
}
trap cleanup EXIT
buildup_port=$((port + 1)) live_port=$((port + 2))
for db in "twin_live_dev_$buildup_port" "twin_live_dev_$live_port"; do
  "$pg_bin/psql" -h 127.0.0.1 -p "$pg_port" -U postgres -qc "DROP DATABASE IF EXISTS $db" postgres
done
export LIVE_DEV_PG_PORT="$pg_port" LIVE_DEV_KEEP=1

log "1/6 build"
heavy pnpm build >"$out/build.log" 2>&1
node apps/web/scripts/check-bundle.mjs >"$out/bundle.txt" 2>&1 || echo "check-bundle exit $?" >>"$out/bundle.txt"

log "2/6 Office scene on the production build"
(cd apps/web && exec pnpm exec vite preview --host 127.0.0.1 --port "$port" --strictPort) \
  >"$out/preview.log" 2>&1 &
preview=$!
for _ in {1..100}; do curl -sf -o /dev/null "http://127.0.0.1:$port/scene.html" && break; sleep .2; done
load office
(cd apps/web && BENCH_OUT="$out/office.json" E2E_PORT="$port" \
  heavy pnpm exec playwright test --project=chromium --repeat-each="${BENCH_REPEAT:-5}" \
  bench-office.spec.ts) >"$out/office.log" 2>&1 ||
  log "office bench failed (see $out/office.log)"
kill "$preview" 2>/dev/null || true
wait "$preview" 2>/dev/null || true
preview=""

log "3/6 scene buildup, cold then warm"
load buildup
(cd apps/web && E2E_PORT="$buildup_port" \
  heavy pnpm exec playwright test --project=chromium --repeat-each=4 scene-buildup.spec.ts) \
  >"$out/buildup.log" 2>&1 || log "buildup failed (see $out/buildup.log)"

log "4/6 mesh save lag"
"$api_py" tools/bench/save_lag.py "twin_live_dev_$buildup_port" "$pg_port" "$out/save_lag.json" \
  >/dev/null 2>"$out/save_lag.log" || log "save lag failed"

log "5/6 live link latency"
load live
# Under load a preset window can miss every pose draw ("Missing pose"); one retry, counted.
for attempt in 1 2; do
  echo "$attempt" >"$out/live-attempts.txt"
  rm -f "$out/live.md" "$out/live-raw.json"
  (cd apps/web && SCENE_BENCH=1 SCENE_REPORT="$out/live.md" SCENE_BENCH_RAW="$out/live-raw.json" \
    E2E_PORT="$live_port" \
    heavy pnpm exec playwright test --project=chromium scene-live.spec.ts) \
    >"$out/live-$attempt.log" 2>&1 && break
  log "live bench attempt $attempt failed (see $out/live-$attempt.log)"
done

log "6/6 API routes"
load api
heavy "$api_py" tools/bench/api_bench.py "twin_live_dev_$buildup_port" "$pg_port" "$out/api.json" \
  >/dev/null 2>"$out/api.log" || log "api bench failed (see $out/api.log)"

load end
python3 tools/bench/collect.py "$out" "$label" "$root/tools/bench/results/$label.json"
log "wrote tools/bench/results/$label.json"
if [ "$quality" = "--quality" ]; then
  cleanup
  trap - EXIT
  bash "$root/tools/bench/quality.sh" "$label"
fi
