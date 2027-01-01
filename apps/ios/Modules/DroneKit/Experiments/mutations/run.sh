#!/usr/bin/env bash
# Every mutation of the joined guard, from any fresh clone. Each script builds
# once, then runs one process per mutation, MUTATION_JOBS at a time (default one
# per core). A survivor or failed control is red.
# run.sh [loss|pad|sweep|original] [mutation ...]
set -uo pipefail
cd "$(dirname "$0")/../.."
export MUTATION_JOBS="${MUTATION_JOBS:-$(nproc)}"
status=0
sets=(loss pad sweep original)
if [ $# -gt 0 ]; then sets=("$1"); shift; fi
for s in "${sets[@]}"; do
  echo "== $s"
  python3 "Experiments/mutations/$s.py" "$@" || status=1
done
exit $status
