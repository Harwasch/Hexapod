#!/usr/bin/env bash
# Every mutation of the joined guard, from any fresh clone. Each script builds
# once, then runs one process per mutation, MUTATION_JOBS at a time (default one
# per core). A survivor or failed control is red.
# The last lines name the unnoticed ones of each set.
# run.sh [loss|pad|sweep|original] [mutation ...]
set -uo pipefail
cd "$(dirname "$0")/../.."
export MUTATION_JOBS="${MUTATION_JOBS:-$(nproc)}"
status=0
log=$(mktemp -d)
sets=(loss pad sweep original)
if [ $# -gt 0 ]; then sets=("$1"); shift; fi
for s in "${sets[@]}"; do
  echo "== $s"
  python3 -u "Experiments/mutations/$s.py" "$@" 2>&1 | tee "$log/$s" || status=1
done
echo "== unnoticed"
for s in "${sets[@]}"; do
  grep -h "flown, survivors\|control failed\|Error" "$log/$s" | sed "s/^/$s: /" || echo "$s: no result"
done
exit $status
