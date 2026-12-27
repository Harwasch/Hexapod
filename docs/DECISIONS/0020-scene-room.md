# 0020. One LiveKit room per scene

Use self-hosted LiveKit for interoperable Swift, browser and Python transports.
Issue scoped credentials server-side. Keep expensive reconstruction off the media
path. PostgreSQL owns durable versions and evidence, with room broadcasts for
freshness and repeatable mesh upserts for late subscribers.

[Protocol v1](../live-protocol.md) uses packed scalars to bound allocation and
latency across the three runtimes without an extra serialization dependency.
A pose takes 38 bytes. An 80 × 60 depth preview takes 9614 bytes and fits one
reliable data packet. This costs about 1.15 Mbit/s at 15 Hz, leaving roughly
3.8 Mbit/s for Live video and mesh. JSON keeps infrequent control and worker
events inspectable. Version bytes and shared vectors guard binary compatibility.
