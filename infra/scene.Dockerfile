# Build from the repository root. RGB-D fusion imports the shared SPZ packer.
FROM ghcr.io/astral-sh/uv:0.8.17 AS uv
FROM python:3.12-slim-bookworm AS builder
COPY --from=uv /uv /bin/uv
WORKDIR /app/tools/live
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY tools/live/pyproject.toml tools/live/uv.lock ./
RUN uv sync --frozen --no-dev --group vision

# Only ship the native CPU kernel, with no compiler in the scene image.
FROM gcc:12-bookworm AS fusion
COPY tools/live/buildup/fusion.cpp /fusion.cpp
COPY tools/live/register/mesh.cpp /mesh.cpp
RUN g++ -std=c++17 -O3 -shared -fPIC -s /fusion.cpp -o /_fusion.so
RUN g++ -std=c++17 -O3 -shared -fPIC -s /mesh.cpp -o /_mesh.so

FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates libgomp1 \
    && rm -rf /var/lib/apt/lists/* && useradd --create-home --uid 1000 scene
WORKDIR /app/tools/live
COPY --from=builder /app/tools/live/.venv .venv
COPY tools/live/ ./
COPY --from=fusion /_fusion.so buildup/_fusion.so
COPY --from=fusion /_mesh.so register/_mesh.so
COPY tools/captures/*.py ../captures/
ENV PATH="/app/tools/live/.venv/bin:$PATH" PYTHONUNBUFFERED=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1
USER scene
RUN python -c "import agent.room, buildup.worker, change.worker, refine, supervisor, vision.worker"
# Use the runtime user's cache and the same size and digest checks as a cold start.
ARG BAKE_LIVE_PEOPLE=0
ARG LIVE_PEOPLE_MODELS
RUN if [ "$BAKE_LIVE_PEOPLE" = "1" ]; then \
        python -c 'from movers.detector import weights; weights("nano")'; \
    fi
CMD ["python", "-m", "supervisor"]
