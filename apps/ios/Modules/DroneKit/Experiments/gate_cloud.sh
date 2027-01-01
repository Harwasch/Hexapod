#!/usr/bin/env bash
# The hover and slow-leg gate from a fresh full clone. Needs Swift 6.2, clang++,
# git, python3 with av, numpy. Scripted wishes only. Prints gate.json.
set -euo pipefail
kit=$(cd "$(dirname "$0")/.." && pwd)
cd "$kit"
ref=$(git rev-parse --verify "${1:-HEAD}^{commit}")
run=$(mktemp -d "${TMPDIR:-/tmp}/drone-gate.XXXXXXXX")
git worktree add --detach "$run/F" 2df255520
python3 - "$run/F/tools/drone/e2e/Sources/Sortie/Loss.swift" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
s = p.read_text()
def sub(a, b):
    global s
    assert s.count(a) == 1, a
    s = s.replace(a, b)
sub("  private var launch: Double?", "  private var launch: Double?\n  private var hoverStart: Int?")
sub("    let wish = order.wish", """    if hoverStart == nil && state.flight == .flying { hoverStart = i }
    let n = i - (hoverStart ?? i)
    let wish = n >= 1200 && n < 2400
      ? FlightWish(phase: .explore, velocity: [0, 0, (n / 100).isMultiple(of: 2) ? -0.2 : 0.2])
      : FlightWish(phase: .hover)
""")
p.write_text(s)
PY
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
cd "$run/F"
# The truncated batch always exits red. check_gate.py judges the two minutes.
python3 tools/drone/e2e/batch.py "$run/out" home:1 --guard "$ref" --simulator 70fe4e803 \
  --tracker 70fe4e803 --explorer 2db0eaff8 --readings realistic --jobs 1 --seconds 125 \
  > "$run/batch.log" 2>&1 || tail -15 "$run/batch.log"
echo "$run/out"
python3 "$kit/Experiments/check_gate.py" "$run/out"
