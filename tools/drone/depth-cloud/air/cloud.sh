#!/usr/bin/env bash
# Start in a cloud clone containing f9f80ada9, Linux Swift 6.2+, clang++, Python with numpy and PyAV/libx265.
set -euo pipefail
: "${OUT:?absolute path to a new cloud output directory}" "${NEW:?candidate git ref}"
mkdir "$OUT"
export B=$(cd "$(dirname "$0")/.." && pwd)
export A=$B/air R=$B/methods PY=python3
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 DRONE_DEPTH_LOG=1
for pair in harness:96faa0081 old:f9f80ada9 last:b68aa88a4 new:"$NEW"; do
 git worktree add --detach "$OUT/${pair%:*}" "${pair#*:}"
done
cd "$OUT/harness"
python3 "$B/record.py" "$B/baseline" 57e698a03 home:{1..24} ranch:{9..16} factory:4 factory:{9..16}
for side in old last new; do
 cd "$OUT/$side"
 export C="$PWD/apps/ios/Modules/DroneTrack/Sources/CTracking"
 case "$side" in
 old) tag=control; bash "$B/make" "$tag";;
 last) tag=final; bash "$B/make" "$tag";;
 new) tag=restored; bash "$A/make" "$tag";;
 esac
 N=3 bash "$B/reduce" "$tag" "$B"/baseline/{home,ranch,factory}-*
done
python3 "$A/results.py" restored 1 9 17 |tee "$OUT/stats.log"
for tag in final restored; do
 mkdir "$OUT/$tag"
 python3 "$R/score.py" "$OUT/$tag" "$B/baseline" "$tag" > "$OUT/$tag/score.log"
done
bash "$A/init"
bash "$A/platform" "$(seq -s ' ' 1 24)" 'control final restored'
python3 "$A/count.py" restored 1 9 17 |tee "$OUT/open.log"
python3 "$A/report.py" > "$OUT/bands.md"
python3 "$R/visible.py" restored "$B"/baseline/home-{1..24} > "$OUT/visible.log"
for start in 1 9 17; do
 f="$A/restored$start.csv"
 if [[ $start == 1 ]]; then f="$OUT/final/all8.csv"; fi
 if [[ $start == 9 ]]; then f="$OUT/final/new8.csv"; fi
 python3 "$A/cells.py" "$start" "$((start+7))" "$f" 'control final restored' "group$start"
done |tee "$OUT/map.log"
# Optional independent closed-loop comparison. Remove diagnostic hooks in both modules.
if [[ ${LIVE:-0} == 1 ]]; then
 cd "$OUT/harness"
 sed '/^python3 .*instrument.py/d' "$A/refresh" |bash
 for C in f9f80ada9 "$NEW"; do
  script=tools/drone/e2e/batch.py
  if [[ $C == "$NEW" ]]; then script="$A/live.py"; fi
  python3 "$script" "$OUT/live-$C" home:1-24 ranch:9-16 factory:9-16 factory:4 \
    --guard be0738b54 --tracker "$C" --simulator f302b3e0a --explorer 57e698a03 \
    --walls own --seconds 60 --readings realistic --jobs 3 --stall 0.35
 done
fi
