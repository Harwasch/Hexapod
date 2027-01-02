#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
scratch=${ROADSIDE_CACHE:-"$HOME/.cache/home-places"}
out=${ROADSIDE_OUT:-../../../models/roadside}
grid=${ROADSIDE_GRID:-../../../src/places/roadside/survey.json}
extra_maps=scans.sha256
source ../shared/rebuild.sh
