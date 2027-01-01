#!/usr/bin/env bash
# Run from the repository root against an isolated, tokenless development API.
set -eu
export E2E_PORT="${E2E_PORT:-57791}" DRONE_API_PORT="${DRONE_API_PORT:-57792}"
export DRONE_SHOTS="${DRONE_SHOTS:-$HOME/.cache/drone-scan/out/e}"
export TMPDIR="${TMPDIR:-$HOME/.cache/drone-scan/tmp}"
mkdir -p "$DRONE_SHOTS" "$TMPDIR"
export DATABASE_URL="${TEST_DATABASE_URL:?Set a disposable local PostGIS URL}"
export ALEMBIC_DATABASE_URL="$DATABASE_URL"
export DRONE_SCANS=owner API_CORS_ORIGINS="http://127.0.0.1:$E2E_PORT"
(cd apps/api && uv run alembic upgrade head)
(cd apps/api && exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port "$DRONE_API_PORT") >"$DRONE_SHOTS/e4-api.log" 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null || true; wait "$server" || true' EXIT
curl --retry 30 --retry-delay 1 --retry-connrefused -fsS "http://127.0.0.1:$DRONE_API_PORT/healthz"
kill -0 "$server"
pnpm --filter @twin/web exec playwright test -c src/scene/drone/playwright.config.mjs --workers=1 --grep "opening ·"
