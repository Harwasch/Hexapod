#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
scratch=${CREEK_CACHE:-"$HOME/.cache/home-places"}
out=${CREEK_OUT:-../../../models/creek}
grid=${CREEK_GRID:-../../../src/places/creek/survey.json}
source ../shared/rebuild.sh
