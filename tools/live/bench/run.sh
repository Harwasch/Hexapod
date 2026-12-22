#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
export HEAVY_CPUS=8 TMPDIR="${TMPDIR:-$HOME/.cache/live-reality-tools/tmp/r6}"
export E2E_PORT="${E2E_PORT:-$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')}"
SCENE_BENCH=1 heavy pnpm e2e scene-live.spec.ts
pnpm exec prettier --write docs/live-link-benchmark.md
