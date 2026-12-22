# T3 · Separate Build from archive completion

The scene holds the decision so the phone can stop and the browser can choose while
the archive is still uploading. The landing page's public scan request is a parcel
enquiry. Paid builds use the existing authenticated capture job ledger. Lock the scene
before the capture, pin photo-reconstruct v18 and commit the deterministic job ID
and choice together. The first quality wins. An idempotent repeat can change Keep
improving. The phone-key path keeps the original site and bundle restrictions.

The video scan path uses the phone's Quick trainer for Fast. High decodes all archive
frames through v18 ARKit ingest. Max also increases pose feature resolution and count,
keeps native training resolution and uses the admitted GPU's maximum Gaussian budget.
Prices are estimates. The existing Modal stage functions in `infra/modal/app.py` handle
cloud work. With storage, DB and Modal already configured, the operator can run the
following against a dedicated queue with only the intended completed archive in it.
The worker claims the oldest pending job. The POST can wake a configured worker.

```bash
curl --fail --silent --show-error -X POST "$SCENE_URL/build" \
  -H "Authorization: Bearer $API_WRITE_TOKEN" -H 'Content-Type: application/json' \
  --data '{"quality":"high","keepImproving":true}'
cd apps/api
WORKER_RUNNER=cloud WORKER_CLOUD_PROVIDERS=modal uv run --extra modal python -m app.worker --once
```

Use `"max"` for Max on a fresh stopped scan. Local tests exercise queueing with
PostGIS and moto. Registration and refinement scheduling run on CPU. The phone's
Fast build and the local camera bench require no Modal allocation.

The hub needs a textured baseline and a rough mount prior. A CPU triangle rasterizer
produces axial depth at image resolution. SIFT correspondences lift to scene space,
RANSAC rejects outliers, and tracked corners refine the solution jointly over three
frames. The first registered pose remains the reference across restarts. An excursion
of at least 2 cm or 0.5° flags drift. Failed fits carry zero quality and the reference
or seed for diagnostics. Only registered poses are published.

The [v1.3 interface](../live-protocol.md) uses a durable SQLite queue per scene.
Run `uv run python -m refine "$SCENE_URL" "$PRIVATE/tiles.sqlite"` from `tools/live`
to consume trusted worker packets, or call the scheduler directly inside T4.
The listener refreshes the switch every two seconds. Consumers refresh before claiming.
The change engine supplies tile evidence and commits local rebuilds.

## Apple pre-flight

Linux exercises LiveLink and AppSupport. On a device check
`ScanQualitySheet.swift` and `CameraScreen.swift` for all choices, prices, upload retry
and web handoff. Check `SharedSessionRecorder.swift`, `Support/ScanRecordingWorker.swift`,
`RoomPublisher.swift` and `ARCameraView.swift` for continuous AR tracking and one LiveKit
identity through Stop, Fast and Observe. Check `CameraActions.swift` and `TrainingScreen.swift`
for local Quick start, cancellation, battery use, background teardown and a subsequent scan.
Run the updated `HexUITests.swift` fixture flows. Model-only and interrupted captures retain
their existing review flow. No Apple compile or live device run is available on Linux.
