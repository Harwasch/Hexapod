#!/usr/bin/env bash
# Run as root from the checkout root in a fresh disposable Ubuntu 24.04 container.
# Preinstall Node 22.12+, pnpm 10.33.0, Go 1.24+ and uv. Use no .env files.
set -euo pipefail
test "$(git rev-parse HEAD)" = ca47aa7bae28e0f433a48c9732bd549065f95873
test ! -e .env
export TMPDIR="$HOME/.cache/drone-scan/tmp" UV_PYTHON=3.12
mkdir -p "$TMPDIR"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y curl build-essential git postgresql-16 postgresql-16-postgis-3 poppler-utils tesseract-ocr tesseract-ocr-eng
pnpm install --frozen-lockfile
pnpm --filter @twin/web exec playwright install --with-deps chromium firefox webkit
(cd apps/api && uv sync --frozen)
(cd tools/live && uv sync --frozen)
pg_createcluster 16 webhook --port 55432 --start
runuser -u postgres -- psql -X -v ON_ERROR_STOP=1 -p 55432 -d postgres <<'SQL'
CREATE ROLE twin LOGIN SUPERUSER PASSWORD 'twin';
CREATE DATABASE twin OWNER twin;
CREATE DATABASE twin_test OWNER twin;
\connect twin
CREATE EXTENSION postgis;
\connect twin_test
CREATE EXTENSION postgis;
SQL
export DATABASE_URL=postgresql+psycopg://twin:twin@127.0.0.1:55432/twin
export TEST_DATABASE_URL="${DATABASE_URL}_test"
export TEST_S3_ENDPOINT_URL=http://127.0.0.1:59000
export TEST_S3_ACCESS_KEY=twin TEST_S3_SECRET_KEY=twin-secret TEST_S3_BUCKET=twin-test TEST_S3_REGION=us-east-1
mkdir -p "$TMPDIR/bin" "$TMPDIR/minio-data"
GOBIN="$TMPDIR/bin" go install github.com/minio/minio@RELEASE.2025-04-22T22-12-26Z
MINIO_ROOT_USER="$TEST_S3_ACCESS_KEY" MINIO_ROOT_PASSWORD="$TEST_S3_SECRET_KEY" \
  "$TMPDIR/bin/minio" server "$TMPDIR/minio-data" --address 127.0.0.1:59000 > "$TMPDIR/minio.log" 2>&1 &
minio=$!
trap 'kill "$minio" ${api:+"$api"} 2>/dev/null || true' EXIT
curl --retry 30 --retry-connrefused --retry-delay 1 -fsS "$TEST_S3_ENDPOINT_URL/minio/health/live"
(cd apps/api && uv run alembic upgrade head && uv run pytest -q)
E2E_PORT=58121 pnpm e2e
export E2E_PORT=58122 DRONE_API_PORT=58123 DRONE_SCANS=owner
export API_CORS_ORIGINS="http://127.0.0.1:$E2E_PORT"
(cd apps/api && exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "$DRONE_API_PORT") > "$TMPDIR/api.log" 2>&1 &
api=$!
curl --retry 30 --retry-connrefused --retry-delay 1 -fsS "http://127.0.0.1:$DRONE_API_PORT/healthz"
pnpm --filter @twin/web exec playwright test --config src/scene/drone/playwright.config.mjs
