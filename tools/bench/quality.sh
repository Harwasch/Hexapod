#!/usr/bin/env bash
# The optional quality half of the overnight bench, merged into the same results file.
#
#   bash tools/bench/quality.sh baseline   # adds to tools/bench/results/baseline.json
#   bash tools/bench/quality.sh after      # adds to tools/bench/results/after.json
#   bash tools/bench/overnight.sh after --quality   # core run, then this
#
# Steps (about 10 min on HGeekom, CPU only, no network after the one-time env set-up):
#   Q1. Photo layer of the Office capture by fullres_photo.build at live and Fast size; the
#       Fast run is the Quality Fast reconstruction time
#   Q2. held-out keyframes: PSNR, SSIM, LPIPS of live vs Fast (photo_quality.py), and of
#       the live keyframes the Office place actually stored
#   Q3. agent: time to first agent element (recorded session) and the judge's replay score
#   Q4. upload: 100 MB through the API's multipart endpoints to moto S3, with a resume at 50 %
# Inputs, both read-only copies outside the repo:
#   QUALITY_CAPTURE  the Office .hexcap (default ~/.cache/live-reality-tools/tmp/office/hexcap)
#   OFFICE_DUMP      the Office place dump (default ~/.cache/live-reality-tools/tmp/office)
# LPIPS needs CPU torch; QUALITY_PY names a Python with torch, lpips and scikit-image, else
# one is made once under ~/.cache/bench-lpips-env (PyPI + the PyTorch CPU index).
set -euo pipefail
label="${1:?usage: quality.sh baseline|after}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"
export TMPDIR="${TMPDIR:-$HOME/.cache/overnight-baseline}"
export HEAVY_CPUS="${HEAVY_CPUS:-4}" HEAVY_MEM="${HEAVY_MEM:-8G}"
port="${E2E_PORT:-5310}"
pg_port="${BENCH_PG_PORT:-55460}"
pg_bin="${PG_BIN:-$HOME/.cache/landing-pg-env/bin}"
capture="${QUALITY_CAPTURE:-$HOME/.cache/live-reality-tools/tmp/office/hexcap/capture.hexcap}"
dump="${OFFICE_DUMP:-$HOME/.cache/live-reality-tools/tmp/office/office.jsonl.gz}"
results="$root/tools/bench/results/$label.json"
out="$TMPDIR/quality-$label"
mkdir -p "$out/photo" "$out/upload" "$out/agent" "$root/tools/bench/results"
log() { echo "[$(date -u +%T)] $*" >&2; }

py="${QUALITY_PY:-}"
if [ -z "$py" ]; then
  env_dir="$HOME/.cache/bench-lpips-env"
  if ! "$env_dir/bin/python" -c "import lpips, skimage, torch" 2>/dev/null; then
    log "making the LPIPS env in $env_dir (once)"
    uv venv -q -p 3.12 "$env_dir"
    VIRTUAL_ENV="$env_dir" uv pip install -q --index-url https://download.pytorch.org/whl/cpu \
      --extra-index-url https://pypi.org/simple torch torchvision lpips scikit-image numpy pillow
  fi
  py="$env_dir/bin/python"
fi
# lpips 0.1 ships its own weights in the pre-1.6 pickle format that torch 2.6+ refuses.
export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1

log "Q1 photo layer, live and Fast size"
(cd tools/pipeline && uv sync -q)
# The unpacked bundle is reused between runs; it is only disk.
heavy tools/pipeline/.venv/bin/python tools/bench/photo_build.py "$capture" "$TMPDIR/quality-photo" \
  >"$out/photo/build.log" 2>&1 || log "photo build failed (see $out/photo/build.log)"
cp "$TMPDIR/quality-photo/build.json" "$out/photo/build.json" 2>/dev/null || true

log "Q2 held-out photo quality (and the Office's recorded live keyframes)"
python3 tools/bench/office_dir.py "$dump" "$out/agent/office" >"$out/agent/office.log" 2>&1 &&
  cp "$out/agent/office/timeline.json" "$out/agent/timeline.json" || log "office dir failed"
heavy "$py" -I tools/bench/photo_quality.py "$TMPDIR/quality-photo" "$out/photo/quality.json" \
  --recorded "$out/agent/office" \
  >"$out/photo/quality.log" 2>&1 || log "photo quality failed (see $out/photo/quality.log)"

log "Q3 agent timeline and judge replay"
(cd tools/live && uv sync -q && site=$("$py" -c "import site;print(site.getsitepackages()[0])") &&
  live=$(.venv/bin/python -c "import site;print(site.getsitepackages()[0])") &&
  PYTHONPATH="$site:$live:$PWD" heavy "$py" -m agent.replay "$out/agent/office" \
    >"$out/agent/replay.out" 2>"$out/agent/replay.log") &&
  tail -1 "$out/agent/replay.out" >"$out/agent/replay.json" || log "agent replay failed"

log "Q4 upload throughput and resume"
pg="$TMPDIR/pg"
mkdir -p "$TMPDIR/pgsock"
test -d "$pg" || "$pg_bin/initdb" -D "$pg" -U postgres --auth=trust >"$out/upload/initdb.log"
started=""
if ! "$pg_bin/pg_ctl" -D "$pg" status >/dev/null 2>&1; then
  "$pg_bin/pg_ctl" -D "$pg" -l "$TMPDIR/pg.log" -w \
    -o "-p $pg_port -k $TMPDIR/pgsock -c listen_addresses=127.0.0.1" start >/dev/null
  started=1
fi
(cd apps/api && uv run -q --with "moto[server]" python ../../tools/bench/upload_bench.py \
  "$pg_port" $((port + 3)) $((port + 4)) "$out/upload" "$out/upload/upload.json") \
  >"$out/upload/bench.log" 2>&1 || log "upload bench failed (see $out/upload/bench.log)"
test -n "$started" && "$pg_bin/pg_ctl" -D "$pg" -m fast stop >/dev/null 2>&1 || true

python3 tools/bench/merge_quality.py "$out" "$results"
log "merged quality metrics into tools/bench/results/$label.json"
