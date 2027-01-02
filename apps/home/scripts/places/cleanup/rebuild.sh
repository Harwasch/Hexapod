#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
scratch=${CLEANUP_CACHE:-"$HOME/.cache/home-places/cleanup"}
out=${CLEANUP_OUT:-../../../models/cleanup}
grid=${CLEANUP_GRID:-../../../src/places/cleanup/survey.json}
mkdir -p "$(dirname "$grid")"
extra_maps=../roadside/scans.sha256
source ../shared/rebuild.sh
