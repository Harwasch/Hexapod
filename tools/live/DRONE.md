# Drone scan handoff

The API only receives. A phone must never wait for it before making a flight decision.
Use the signed-in owner's bearer on the canonical API. The server defaults to
`DRONE_SCANS=off` (404), `owner` restricts this to the founder, and `on` admits each
account to its own places. Shared phone keys, paired viewers, workers and support
grants cannot publish flights. As elsewhere, tokenless local development acts as
the founder. All operations below are relative to `/api/v1`.

## Flight

1. Finish placing the spin scan. Persist a **new** scan UUID locally before
   `POST /scenes/{placeId}/drone` with `{scanId, spinScanId, name, simulated}`.
   The response is a ScanRead including `sensorId`. Repeat the same call after a
   lost reply or a battery swap. Only a simulated scan in an empty place can omit
   `spinScanId`.
2. At most once per second, send the newest DroneFrame to
   `POST /scenes/{placeId}/drone/versions`. This owner-only entrance calls the
   ordinary version writer. The whole HTTP body including base64 must fit 180,000
   bytes. Aim for 150,000 bytes (about 111 kB binary). Send Content-Length.
   A 429 means drop and wait. Identical retries return the original element.
3. Send `sensorId`, increasing integer `sequence` (gaps allowed), `leg` (start at
   zero, increment on battery change), `flight` (Telemetry.Flight), `tracking`
   (PoseEstimate.State), optional `batteryPercent`, `deviceMs` (monotonic capture
   ms within the leg) and `capturedMs` (the same instant in Unix ms). Calibrate
   the phone's wall clock before starting. No queued catch-up. For locked
   frames include `body` and `camera` as [x,y,z,qx,qy,qz,qw] in spin metres, Y up,
   nose along −Z. `previewBase64` contains T2KF as in buildup.geometry.Frame.patch,
   axial millimetres and an unrotated sensor-space JPEG. Unlocked updates omit
   all three fields. A grounded update leaves the scan resumable.
4. The web session consumes `GET /scenes/{placeId}/drone/{sensorId}?after={version}`.
   This returns server time and the latest 64 newer rows, oldest first. Background
   catch-up uses the normal room snapshot. Stop only after the last battery using
   `POST /scenes/phone/{scanId}/stop` or match below.

## USB import, then Wi-Fi

Keep each full-rate local picture log, including the camera in the original spin
frame, even where there is no mobile service. Use the measured lens at recording
resolution. Only match files with independently identified common pictures. A
record button timestamp, clip duration, or file modification time is insufficient.

1. `drone_files.describe(clip)` gives the JSON for each recording. Use decoded
   presentation timestamps relative to that file's first picture (`ptsUs`), the
   phone's local monotonic times (`logUs`), and at least three independent sync
   pairs `[fileFrameIndex, logIndex]` including first and last video frames.
   Both arrays use integer microseconds and zero-based indexing.
2. `POST /scenes/{placeId}/drone/match` with `{scanId, sensorId, clips}` in order.
   It verifies the timelines and starts one v1 capture. The response has
   `captureId` and one result per clip with SHA-256, offset, worst error in µs
   and a log index for every video frame. A mismatch or ambiguity fails closed.
   Retries must describe identical files. The API checks the supplied timestamps.
   Identifying the common pictures and verifying the local file bytes are the
   importer's responsibilities.
3. Pair each video frame with the returned log entry. See `drone_files.bundle`
   for a lossless remux of compatible recordings into one v1 capture.hexcap.
   Give the normal upload queue that archive and **the same scanId** as bundle
   UUID. `PUT /captures/bundles/{scanId}` recovers the capture. Use its standard
   bundle-upload, parts and complete routes, then `POST /scenes/{placeId}/build`
   with `{scanId}` for the textured mesh. Never run a paid build in local tests.

## Live mission

The guide's `POST /scenes/{placeId}/mission` only proposes. The owner screens share
`/scenes/{placeId}/mission/{scanId}` for one registered drone. All coordinates are
in the spin frame. Only the phone publishes its measured map.

After the phone registers a scan and submits a plan, the owner can open the
drone in the web camera picker. `GET /scenes/{placeId}/mission/{scanId}/outline`
returns the held candidates, north, height limit and latest proposal. A new
request uses those candidates with the same guide. A confirmation posts the
displayed `revision` and `shown` proposal to `/outline`. A changed proposal
requires fresh review. Review never changes the flight map or starts a flight.
The phone still checks and confirms its flight boundary locally.

1. `PUT` a DroneMap just after a locked flying frame. Include its `sequence`
   and `leg`, arrays of MissionOutline named `scan`, `mayFly`, `avoid` and
   `found`, and `done` as IDs from `scan`. Include `question` for an active
   discovery. Its `id` is unique per leg, `target` names one found outline,
   `batteryPercent` is the cost and `expiresAt` is a UTC timestamp up to
   30 seconds from the phone’s question. Include floor and ceiling on that
   discovery. The opening frame fixes the picture. Keep the question
   and its target identical across updates. Omit the question to withdraw it.
2. `GET` returns DroneBoard, including `now`, `areas`, `pictureVersion`,
   `answer` and `muted`. Poll while flying. Bind everything to the current
   leg. Use the flight log for liveness. Never wait on this read to fly.
3. Both screens `POST` to the same URL plus `/answer` with `leg`, `questionId`,
   `choice` (`scan`, `notNow`, `dontAsk`) and `shown`, the exact MissionOutline
   displayed, including source, error and vertical bounds. Render the returned
   `answer`. Only the winning write returns `won: true`. A conflict means refresh.
   Do not queue or replay a tap on reconnect.
4. On the phone consume the winning choice once for its live question. Match
   leg, ID, deadline and the entire frozen proposal against current evidence.
   Recheck all local guard limits. A yes confirms only this scan target and
   grants no flight permission. Discard a mismatch. Only the phone publishes
   any resulting change. Respect `muted` until the next leg.

## Local simulated sender

From tools/live, run `uv run python -m sim.drone --port 8000 --frames 24 --pause-at 14`
through the compile wrapper. Only loopback is accepted. The optional
`DRONE_LOCAL_TOKEN` is for a local server with authentication. Open the printed
scene.html fragment. Add `--question` to open a discovery after six seconds and
choose `--site studio`, `--site factory` or `--site property`. The sender stops transmitting after the requested frames.

The focused browser test starts that sender. With a local tokenless API on
`DRONE_API_PORT` allowing `http://127.0.0.1:$E2E_PORT`, run
`pnpm --filter @twin/web exec playwright test -c src/scene/drone/playwright.config.mjs`
through the wrapper. Set `DRONE_SHOTS` to an existing directory to record the run.
