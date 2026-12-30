#!/usr/bin/env bash
# Blender 4.2, Python with NumPy + Pillow (WebP, DejaVu Sans), Node.
# From apps/home: bash scripts/models/rebuild.sh [gauge camera lidar drone thermal puck air motion phone tag plc power vib any robot state leak weather scale]
set -euo pipefail
cd "$(dirname "$0")/../.."
export HEAVY_CPUS=4 HEAVY_MEM=7G OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4
work=$(mktemp -d "${TMPDIR:?}/studio.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
mkdir "$work/studio"
if ! (( $# )); then set -- gauge camera lidar drone thermal puck air motion phone tag plc power vib any robot state leak weather scale; fi
for asset in "$@"; do
  case "$asset" in
    gauge|camera|lidar|drone|thermal|puck|air|motion|phone|tag|plc|power|vib|any|robot|state|leak|weather|scale) ;;
    *) echo "Unknown model $asset" >&2; exit 1 ;;
  esac
  heavy "${BLENDER:-blender}" --background --factory-startup --threads 4 \
    --python-exit-code 1 --python scripts/models/build.py -- "$work/studio" "$asset"
  heavy "${PYTHON:-python3}" scripts/models/bake.py "$work/studio" "$asset"
done
heavy node scripts/pack.mjs "$work"
