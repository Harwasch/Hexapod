#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
scratch=${CREEK_CACHE:-"$HOME/.cache/home-places"}
mkdir -p "$scratch/maps" "$scratch/tmp"
export TMPDIR="$scratch/tmp" PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4
while read -r hash file; do
    asset=${file%.jpg}
    dest="$scratch/maps/$file"
    if ! test -f "$dest"; then
        curl -fsSL "https://dl.polyhaven.org/file/ph-assets/Textures/jpg/2k/$asset/${asset}_diff_2k.jpg" -o "$dest"
    fi
    echo "$hash  $dest" | sha256sum -c -
done < scans.sha256
hwpy build.py "$scratch" "${CREEK_OUT:-../../../models/creek}" "$@"
hwpy grid.py "${CREEK_GRID:-../../../src/places/creek/survey.json}"
../../../../../node_modules/.bin/prettier --write "${CREEK_GRID:-../../../src/places/creek/survey.json}"
