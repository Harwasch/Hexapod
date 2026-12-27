# 0021. Project observations first and replace them by scene tile

A joining video subscriber can wait for a decodable frame. That put one early
measurement over four seconds. [Room v1.2](../live-protocol.md) sends up to two
small scan-only JPEGs with their exact pose and intrinsics on the reliable depth
lane. The worker pairs each with its own depth timestamp. Subsequent views use
the video track. Prefer the video user timestamp, falling back to the latest
sensor frame notice for senders without metadata. The fallback can misregister
fast pans. Skip stale depth and reject blurred or redundant views. Never use
a fixed camera's RGB as the phone texture.

## Local worker

Each accepted observation is an immutable JPEG and depth grid. The scene
element records where and when to draw it. The browser builds triangles only
between nearby depth samples, leaving discontinuities open. The Cameras layer
keeps the observation markers after projection fades.

Batch about two seconds of neighbouring views per phone. Backproject in
scene metres, estimate confidence from neighbouring depth support and fit
position and colour with two robust least-squares passes in 4 cm cells. The
scale follows the pixel footprint. The v1 depth packet carries no hardware
confidence plane. Reuse the repository SPZ packer and the training console's
Spark mesh, precision, antialiasing and shutdown path. Fade each patch over
550 ms only after the corresponding tile appears in Spark's displayed set.
Keep the previous tile through asynchronous decode and cancel obsolete loads.

The IDs describe groups of views with spatial bounds, so a local rebuild can
select intersecting tiles. Add a new ID for new coverage. To refine a tile,
read its keyframe evidence, send its current version as `expectedVersion` and
retain the ID. The API checks under the scene lock and stores bytes and metadata
in one transaction. Only metadata crosses the room. Small previews live in
Postgres for local replay with no object-store dependency. They are retained
with history until scene deletion. Long captures will need a storage policy
and a bounded viewer cache. This path does not handle full-resolution training.

## Running a scan

For the private development stack use `tools/live/scripts/dev-up.sh --synthetic --sim`.
It starts one CPU worker before the simulated phone. The synthetic database is
isolated by E2E_PORT because tracks can have different Alembic heads. Stop with
`tools/live/scripts/dev-down.sh` in the same environment.

For a separately managed room set SCENE_URL to the API URL ending in
`/api/v1/scenes/<uuid>` and provide API_WRITE_TOKEN via the environment when
configured. Start **one** subscriber before the scan. From the repository root
the local command is

```sh
(cd tools/live && HEAVY_CPUS=4 heavy uv run python -m buildup "$SCENE_URL")
```

The operator can opt in to paid GPU refinement with

```sh
(cd tools/live && HEAVY_CPUS=4 heavy uv run --with modal==1.6.2 --with pyyaml==6.0.3 python -m buildup --gpu "$SCENE_URL")
```

The worker publishes CPU tiles immediately. A separate queue holds at most
two waiting tiles, favouring recent coverage while the GPU starts. The ephemeral
Modal app reuses the v18 image, pinned gsplat and the pipeline's frozen ring
adapter. It gets only CPU seeds, the previous tile, camera matrices and reduced
RGB and validity masks. One L4 runs 24 Adam steps per batch with fixed poses,
without densification. Accept only finite, bounded updates that reduce masked
mean absolute RGB error on the supplied views. This is a training-view check.
It makes no held-out quality claim. Repack locally and conditionally publish
the improved tile. A stale update, failed call or rejected fit leaves the
current scene intact. No automated GPU job runs after Stop.

## Pre-flight

- Linux Swift tests cover LiveLink vectors and AppSupport. On Apple hardware
  check `apps/ios/App/RoomPublisher.swift` behind the iOS / ARKit / LiveKit
  guard. Compile and verify Core Image thumbnail encoding, preview dimensions,
  the depth pixel centres, and registration through video rotation or cropping.
  The capture writer and raw upload path are unchanged.
- The CUDA rasterizer and Modal execution require an operator run. Local tests
  cover the request, trainer invocation, real CPU autograd with a test
  rasterizer, frozen neighbour, rejection and conditional version write.
