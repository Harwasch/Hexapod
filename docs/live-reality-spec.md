# Live Reality: live scan to Reality View

Approved concept: <https://claude.ai/artifact/XwrbtsWecqZwVCesJZ9anJ> (Harrison, 2026-12-19). This file is the build
spec. Everything is built from the start: no phased MVP.

## The product

One product. The iPhone app starts a scan and joins a realtime **scene room**. The web app (`apps/web`, a new scene
view per scanned scene, separate from the globe) shows the scene building live. After the scan, the phone becomes an
observe sensor, moving or parked. Several phones, TP-Link Tapo cameras (living room test bed) and future sensors
(robots, thermal, audio) feed one live **Reality View**.

Scan and Observe are two presets on one adaptive budget dial, not two systems. Every sensor speaks the same protocol
into the same scene. Only the amount it sends changes.

## Rules

- Minimal text in app UI: no subtitles, captions, taglines or explainer sentences. One headline per screen; visuals
  carry it. The web scene view must look like a shipped product.
- Simulated or synthetic things are labelled Simulated in the UI (repo rule).
- Every scene element is tagged **observed / inferred / predicted / unknown** (colours: observed `#e9edf2`,
  inferred `#0a5cff`, predicted `#ffb400`, unknown `#6b7380`).
- Tests run on HWGeekom. No new CI, no macOS or TestFlight dispatch, no production deploy (API, Modal, Fly).
- Technical choices are engineering calls, recorded in `docs/DECISIONS/`.

## Architecture: three speed lanes

| Lane   | Target           | Work                                                                         |
| ------ | ---------------- | ---------------------------------------------------------------------------- |
| Fast   | under 1 s        | poses, LiDAR mesh chunks, live video, people and pets, on-phone change check |
| Medium | seconds          | projected photo layer, incremental splat preview on GPU                      |
| Slow   | minutes to hours | agent model refinement, full-quality training (v18 recipe)                   |

All lanes write into one **versioned scene** (splat tiles, mesh, objects, event log, raw archive), so the web view
only ever gets better.

Columns: Sensors (iPhone scanning, iPhone observing, Tapo cameras, later robots) → Edge (on phone: poses, mesh
chunks, change check, budget dial; home hub on HWGeekom: go2rtc pulls Tapo RTSP, clock sync, sub-stream always, main
on bursts) → Live relay (WebRTC scene room per scene, LiveKit-class SFU, self-hostable; raw upload behind it) →
Scene services (pose + mesh fuser, live build-up, movers, agent, full train) → Scene memory + web.

## T1 Live link

- One stream protocol for every sensor: a WebRTC scene room (LiveKit, self-hosted). Run locally on HWGeekom for the
  living-room test; prepare Fly config, never deploy it.
- Phone publishes live video + a data channel: ARKit poses at 30 Hz, LiDAR mesh anchor deltas, depth.
- Home hub on HWGeekom: go2rtc pulls Tapo RTSP (sub-stream always, main stream on bursts), clock sync, publishes into
  the room.
- Per-sensor adaptive budget dial, presets:

| Preset | Budget                    | Sends                                                                                                                              |
| ------ | ------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| Idle   | ~0.1 Mbit/s               | poses 10 Hz, 360p 1 fps thumbs, on-phone change check                                                                              |
| Watch  | ~1 Mbit/s                 | poses 30 Hz, 720p 10 fps, depth 1 fps                                                                                              |
| Live   | ~5 Mbit/s                 | poses 30 Hz, 1080p 30 fps, depth 15 fps, mesh deltas                                                                               |
| Scan   | Live preview + raw behind | as Live, plus full raw 4K video, all depth and stills (~50 Mbit/s) uploaded behind it via the existing resumable background upload |

- Auto burst on detected change.
- **Pass:** pose + mesh on web under 0.5 s on LAN; real bitrates measured.

## T2 Live build-up

- Web scene view with layer toggles: **Photo** (projected keyframes, then an incremental splat preview on GPU
  streamed in, reusing the training console streaming), **Mesh** (LiDAR), **Agent model**, **Cameras** (live
  frustums + pose trail per sensor), **Live** (movers).
- **Pass:** first splat within 30 s of scan start.

## T3 Scan to observe

- After Stop, **no automatic full training**. A quality choice: **Fast** (on phone, free), **High** (cloud, v18
  recipe, all frames, ~$1–4), **Max** (cloud, full res, max detail, ~$4–12).
- **Keep improving** (continual improvement loop as new observations arrive) is a **separate switch** from quality.
- Tapos register to the baseline by matching their frames to baseline renders; calibration stored per sensor.
- **Pass:** Tapo pose under 2 cm / 0.5° against a measured check.

## T4 Live Reality View

- People, pets and moved objects live.
- Change engine (Reality View design, <https://claude.ai/artifact/KvqLWYeQQU37mi2sz2zt8M>): render the expected view
  at each sensor pose, compare with the real frame, 3D ray voting, local rebuild with the rest frozen, versioned tiles.
- Event log + time scrubber to go back in time.
- **Pass:** person on web under 1 s, ~15 cm; a moved chair caught and rebuilt.

## T5 Agent model

- Builds the scene the way a room is built: **shell** first (floor, walls, ceiling, openings; outdoors ground, slope,
  paths), then **big** objects, then **small**, then **movers**.
- Per object: **spot** (segment a new thing in any feed) → **match** the library (known / changed / new instance /
  new class / unsure) → **place a proxy** (right size and pose) → **refine** (shape, texture, joints, physics, each at
  its own rate) → **check** (render at real sensor poses vs held-out frames) → **commit** a versioned object with its
  evidence, or reject.
- Object library with class vs instance knowledge and persistent identity.
- Property refresh rates: person skeleton 30 Hz, object pose 10 Hz, clothing per move, body shape per visit,
  furniture shape on change, face/fine detail on close views, mass/friction per event.
- Experiments: **E1** frontier video model positions vs tape-measure truth (10 objects, 2 Tapos + phone); **E2** spot
  the moved object (render vs real pairs, hit rate and false alarms); **E3** refine loop held-out score before/after,
  zero regressions.

## Plus

- Physics prediction between observations (predicted motion must beat last-seen pose).
- History revisions with provenance: what happened vs what we believed then vs what we learned later.

## Flow

Start scan (phone joins the room) → builds live (web shows mesh, photos, path) → Stop (raw finishes uploading) →
pick quality (Fast/High/Max; Keep improving its own switch) → hand off (park the phone or keep walking; Tapos
register to the baseline) → observe (movers live, changes rebuild locally) → history (scrub back, refine an event).

## Latency targets

| Thing                  | Target      |
| ---------------------- | ----------- |
| Camera poses           | 30–100 ms   |
| LiDAR mesh chunk       | 150–400 ms  |
| Live video on scene    | 150–500 ms  |
| Person or pet appears  | 0.3–1 s     |
| Photo layer, projected | 0.5–2 s     |
| Splat preview          | 10–30 s     |
| Agent proxy object     | 30 s–2 min  |
| Full-quality splat     | 15–40 min   |
| Agent refined object   | 30 min–10 h |

## Reuse

iPhone 4K + LiDAR capture and background upload, v18 pose BA training, live training console
(`apps/web/src/view/live*.ts`, `apps/api/app/services/live*.py`), Metal viewer, model-mode mesh engine, the Reality
View change engine design. The globe joins later as one more way into a scene.
