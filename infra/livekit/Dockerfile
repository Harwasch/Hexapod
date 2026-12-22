# syntax=docker/dockerfile:1
# Pinned linux/amd64 archive, identical to the locally exercised server.
FROM debian:bookworm-slim AS server
ADD --checksum=sha256:29343c0fec9fd0ef87e68fd339eb7aae4b8c9c22217db7b5695bb0290f91eb54 https://github.com/livekit/livekit/releases/download/v1.14.1/livekit_1.14.1_linux_amd64.tar.gz /tmp/server.tgz
RUN tar -xzf /tmp/server.tgz -C /usr/local/bin livekit-server

FROM python:3.12-slim-bookworm
COPY --from=server /usr/local/bin/livekit-server /usr/local/bin/
COPY infra/livekit/start.py /start.py
USER nobody
ENTRYPOINT ["python", "/start.py"]
