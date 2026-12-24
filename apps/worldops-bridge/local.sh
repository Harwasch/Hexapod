#!/usr/bin/env bash
# Local Linux suite and cross-build. Run from any directory.
set -euo pipefail
umask 077
ulimit -c 0
cd "$(dirname "$0")/../.."
export T="$HOME/.cache/tapo-bridge-tools"
export TMPDIR="$T/tmp" XDG_RUNTIME_DIR="$T/run" DOTNET_CLI_HOME="$T" DOTNET_ROOT="$T/dotnet"
# Keep the existing Playwright install visible when isolating the tool cache.
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-${XDG_CACHE_HOME:-$HOME/.cache}/ms-playwright}"
export XDG_CACHE_HOME="$T/cache"
# pnpm licenses reads the installation store, even with node_modules present.
export npm_config_store_dir="${npm_config_store_dir:-$T/pnpm}"
export NUGET_PACKAGES="$T/nuget" NUGET_HTTP_CACHE_PATH="$T/http" XDG_DATA_HOME="$T/data"
export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_GENERATE_ASPNET_CERTIFICATE=false DOTNET_PROCESSOR_COUNT=4
export UV_CACHE_DIR="$T/uv" UV_PYTHON_INSTALL_DIR="$T/python" UV_CONCURRENT_DOWNLOADS=4
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 GOMAXPROCS=2 RAYON_NUM_THREADS=3
export PATH="$DOTNET_ROOT:$T:$PATH" HEAVY_CPUS=4 HEAVY_MEM=10G
export NODE_OPTIONS=--max-old-space-size=5120 VITEST_MAX_WORKERS=2 npm_config_workspace_concurrency=2
mkdir -p "$TMPDIR" "$XDG_RUNTIME_DIR" dist
relay="$PWD/apps/worldops-bridge"
live="$PWD/tools/live"
work=$(mktemp -d)
cleanup() {
  rm -rf "$work"
}
trap cleanup EXIT
fetch() {
  if ! test -s "$T/$1"; then
    curl --fail --location --silent --show-error --retry 2 "$2" -o "$work/download"
    mv "$work/download" "$T/$1"
  fi
  echo "$3  $T/$1" | sha256sum --check
}
package() {
  fetch go.zip https://github.com/AlexxIT/go2rtc/releases/download/v1.10.0/go2rtc_win64.zip 59a5db8a77f6c364ec0ff604d42d3bc39455d7bdde344569753d62750bd20a8b
  fetch embed.zip https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip 52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964
  local stage="$work/windows/WorldOpsBridge" hub="$work/windows/WorldOpsBridge/Hub"
  mkdir -p "$hub/hub"
  unzip -qo "$T/embed.zip" -d "$hub"
  (cd "$live" && uv export --frozen --no-dev --no-emit-project --no-emit-package scipy \
    --no-emit-package pillow --no-emit-package livekit-api >"$work/runtime.txt")
  uv pip install --target "$hub" --python-version 3.14 --python-platform windows \
    --only-binary :all: --require-hashes -r "$work/runtime.txt"
  cp "$live"/hub/{__init__,bridge,pump}.py "$hub/hub/"
  cp "$live"/{link,protocol}.py "$hub/"
  test -s "$hub/livekit/rtc/resources/livekit_ffi.dll"
  (cd "$hub" && find . -type f -printf '%P\0' | LC_ALL=C sort -z | xargs -0 sha256sum) >"$work/manifest"
  dotnet publish "$relay/WorldOpsBridge.csproj" -c Release -r win-x64 -maxcpucount:4 --disable-build-servers \
    -p:HubManifest="$work/manifest" -o "$work/app"
  cp "$work/app/WorldOpsBridge.exe" "$stage/"
  unzip -p "$T/go.zip" go2rtc_windows_amd64.exe >"$stage/WorldOpsGo2rtc.exe"
  cp "$relay/relay.yaml" "$stage/worldops.yaml"
  cp "$relay/viewer.html" "$stage/worldops-viewer.html"
  cp "$relay/WINDOWS-TEST.md" "$stage/"
  mkdir "$stage/WorldOpsPlayer"
  cp "$relay/player/stream.html" apps/tapo-relay/player/{video-stream.js,video-rtc.js} "$stage/WorldOpsPlayer/"
  (cd "$work/windows" && zip -q -1 -r "$work/bridge.zip" WorldOpsBridge)
  unzip -tq "$work/bridge.zip"
  mv "$work/bridge.zip" dist/WorldOpsBridge-win-x64.zip
  unzip -Z1 dist/WorldOpsBridge-win-x64.zip | grep -v '/$' | LC_ALL=C sort >dist/WorldOpsBridge-win-x64.contents.txt
  cut -d/ -f2 dist/WorldOpsBridge-win-x64.contents.txt | uniq -c
  sha256sum dist/WorldOpsBridge-win-x64.zip
}
if [[ ${1:-} == package ]]; then package; exit; fi
fetch go2rtc https://github.com/AlexxIT/go2rtc/releases/download/v1.10.0/go2rtc_linux_amd64 4446615151954aa0dd107f69f93cbc643058d891c685c02ac93c385c67c5b922
chmod +x "$T/go2rtc"
export LIVE_DEV_DB="twin_live_dev_bridge$(python3 -c 'import secrets;print(secrets.token_hex(8))')"
export TEST_DATABASE_URL="postgresql+psycopg://postgres@127.0.0.1:55441/$LIVE_DEV_DB"
export E2E_PORT="${E2E_PORT:-5391}"
(cd "$live" && uv sync --frozen --python 3.12)
(cd apps/api && uv sync --frozen --python 3.12)
apps/api/.venv/bin/python "$live/scripts/dev_database.py"
cleanup_database() {
  cleanup
  apps/api/.venv/bin/python - <<'PYTHON'
import os, psycopg
from psycopg import sql

name = os.environ["LIVE_DEV_DB"]
assert name.startswith("twin_live_dev_bridge")
with psycopg.connect("postgresql://postgres@127.0.0.1:55441/postgres", autocommit=True) as db:
    db.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
PYTHON
}
trap cleanup_database EXIT
(cd apps/api && ALEMBIC_DATABASE_URL="$TEST_DATABASE_URL" uv run alembic upgrade head)
dotnet build "$relay/tests/Logic.csproj" -c Release -maxcpucount:4 --disable-build-servers
dotnet "$relay/tests/bin/Release/net10.0/Logic.dll"
cp apps/tapo-relay/tests/*.cjs "$work/"
cp -r apps/tapo-relay/player "$work/RealityViewPlayer"
node "$work/check-bridge.cjs"
node "$work/check-timing.cjs"
(cd "$live" && uv run python -m scripts.bridge_test)
package
if [[ ${1:-} == bridge ]]; then
  (cd apps/api && uv run pytest -q tests/test_tapo.py)
  (cd "$live" && uv run pytest -q -s tests/test_bridge.py tests/test_automatic.py)
  pnpm --filter @twin/web exec vitest run src/scene
  exit
fi
pnpm format:check
pnpm lint
pnpm typecheck
pnpm test
pnpm contracts:check
for project in tools/live apps/api; do
  (cd "$project" && uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest -q)
done
env -u LIVE_DEV_DB pnpm e2e
