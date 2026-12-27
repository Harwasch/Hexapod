# Hex for iPhone · December 2026

This is a code walk on HWGeekom. Paths below are relative to `apps/ios`. Line
numbers refer to this worktree unless marked **3f6f4f70f**. The phone report
establishes symptoms. The reproductions establish mechanisms. No recording
from that phone was available for attributing a particular rejection. Costs,
latency, image quality and touch ergonomics still need device measurements.

## What happened on the old build

- **All red.** At **3f6f4f70f**, `App/Support/StillGate.swift:43–56`
  added three adjacent lines before measuring their maximum gradient. On a clean
  diagonal step the three edges occur at different columns. Contrast triples
  while the peak stays single. Linux measured **3.0 px** for a one-pixel edge.
  `App/MeshScan.swift:439–441` rejected it at 2 px. Only accepted hits built
  the table at lines 458–467. With no table every local vertex starts at 1
  (`Modules/LiveSplat/Sources/LiveSplat/ScanMeshRenderer.swift:86–88`) and
  the shader leaves it red (`Shaders/ScanMesh.metal:48–52,96–103` in that module).
  The new measurement aggregates independent peaks and measures **1.0 px**.
  A four-pixel ramp still fails. The synthetic walk reaches amber then green.
  A blur burst stays red. Signed hash insertion and independent unsigned
  lookup agree on negative coordinates and collisions. No hash mismatch was
  demonstrated. The existing Apple readback test still needs to run on Metal.
- **Other ways to get the same symptom.** The old timeline required both
  confidence maps before nominating any shutter
  (`App/Support/ScanRecordingWorker.swift:83–105`, `App/MeshScan.swift:322`).
  A missing smoothed confidence map could stall a perfectly usable raw stream.
  The old sharpness reader accepted only 8-bit bi-planar images
  (`App/MeshScan.swift:370–381`). The new path handles high-bit luma and
  uses shutter EXIF when present. Insufficient detail, flat walls, resolution
  below 4000 px wide and actual camera errors can still leave zero useful views.
  Distinguish no requests, no returned images, no candidate gains and failed
  uploads by inspecting the new event stream.
- **The exclamation mark.** At **3f6f4f70f**, stop detached ingress immediately
  (`App/SharedSessionRecorder.swift:90,102–104`). The completion at
  `App/MeshScan.swift:415–423` discarded a shutter arriving after stop.
  With zero accepted stills, `Modules/Capture/Sources/Capture/Bundle.swift:311–314`
  threw `incomplete` before publishing a manifest. Only JPEGs had been written
  incrementally, with their metadata held in memory until finish. The catch at
  `App/SharedSessionRecorder.swift:120–135` cancelled the writer and emitted
  failure. `App/CameraActions.swift:234–243` never got a saved URL, so the
  post-scan sheet never queued upload. `App/Support/LocalCaptures.swift:48`
  excluded that directory from Captures and relaunch. The test found an
  invisible directory and a missing `stills.json`. This does not establish
  physical deletion. Upgrading in place may reveal old stranded data.
- **Drift.** Model already sampled one ARFrame for image, view, projection and
  transforms (`App/MeshScan.swift:121–143` on the old build). But moving an
  anchor across a voxel left its credit behind. The correction fixture moved
  22 cm, measured red at the new position and amber at the old one. The new
  reducer moves evidence, including directions, and keeps a single history at
  collisions. Both mesh modes now draw local vertices with the current frame's
  transforms. The immutable colour table carries the poses used to build it,
  so a render-time correction can move the mesh before the next table update.
  This addresses stale transforms and colour slip. It cannot correct ARKit
  tracking drift, rolling shutter, changed topology or calibration errors.

## Ten changes in implementation order

1. Give every scan a durable local identity and an immediate, orbitable result.
2. Build one resumable on-device reconstruction queue and one native viewer for both engines.
3. Ship the triangle engine with actual shutter depth, gravity and a textured USDZ.
4. Ship Apple area capture with full original HEICs and its own checkpoints.
5. Make every shutter legible through surface colour, edge shape and haptics.
6. Replace the home control stack with one stable camera and thumb dock.
7. Turn Captures into an offline gallery with a live model on every usable tile.
8. Separate local quality, upload and paid refinement into independent visual states.
9. Connect the globe, native viewer and in-place camera with one persistent selection.
10. Make questions, permissions and settings contextual, with no instructional copy.

## Screen walk and visible string decisions

**Visual rule.** Use one amber primary action, teal for verified completion
and red for an actionable failure. Pair colour with shape and haptics. Keep
44 pt targets, VoiceOver names, meaningful values, Reduce Motion and high
contrast. Keep real site names, dates, units, user questions and answers.
Retain **Simulated** for fake data, the system permission purpose strings,
and short explicit cost and destructive confirmations. Move operational
details to a deliberately opened diagnostics export. No captions, coaching
sentences, onboarding carousel, or progress slogans. This section specifies
the next UI pass. This run only changes failure and recovery presentation.

| Area and code evidence                                                                                                                                                                               | Problem and next interaction                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Launch, home and camera fallback · `App/HexApp.swift:20–39`, `App/DebugMenu.swift:28–62`, `App/CameraScreen.swift:140–155,230–257,275–332`                                                           | Launch retains Cesium before it is needed. Reappearance rebuilds the camera model. The picker, site, globe, gear, thumbnail, mic and capture controls compete. Keep one camera owner across navigation, defer WebKit until globe intent and keep a single fixed bottom dock. Slide between splat and cube with the shutter stationary. Replace the camera-unavailable menu and its Retry, Captures, Globe and Settings strings with the same working icon dock over the last safe image. Disable capture only.                                                                         |
| Onboarding, hardware and permissions · `App/ARCameraView.swift:15–27,125–135`, `App/SharedSessionRecorder.swift:80–87`, `Modules/Voice/Sources/Voice/SpeechVoice.swift:22–39`, `project.yml:105–109` | A generation-number check cannot establish individual engine capability. Location authorization currently starts during recording and microphone permission or asset installation can consume the first press. Probe capabilities separately. Make the first camera tap request camera access, site-pin tap request location and mic tap prepare voice. Keep library access independent. A crossed-out device icon opens the relevant Settings path. Preserve system usage descriptions.                                                                                               |
| Site picker · `App/CameraScreen.swift:589–632`, `App/CameraActions.swift:552–557`                                                                                                                    | A text list separates GPS from place and has no spatial check. Replace Site, Use GPS and Sites unavailable with a map sheet, selected pin, uncertainty circle, locate button and offline retry. Keep the actual place name. Show an unplaced scan as unplaced.                                                                                                                                                                                                                                                                                                                         |
| Splat scan · `App/CameraScreen.swift:84–105,289–314`, `App/CameraActions.swift:371–405`, `Modules/LiveSplat/Sources/LiveSplat/LiveSplatControls.swift:22–45`                                         | Ring sectors, striped mesh, optional discs and live splats use different feedback. Keep one surface contract across renderers. Use a thin outline for missing area, holes in the ring for missing angles and a moving notch toward the next useful side. A still camera stops motion cues. Replace the floating tip capsule and diagnostics with on-surface cues. Keep elapsed time only while recording.                                                                                                                                                                              |
| Model scan · `App/CameraScreen.swift:70–82,281–295,320–324`, `App/Support/ModelSurvey.swift:74–135`, `App/MeshScan.swift:415–490`                                                                    | The ring saturates at eleven photographs even when one wall owns them all. Flashing the entire screen obscures alignment. Derive the ring from visible surface area and separated views. Use a hollow reticle for out-of-range, double edge for blur, amber stipple for one useful angle, green edge then bare camera for complete. Pulse the credited patch and shutter together only after disk acknowledgement. Put an explicit manual shutter under the thumb.                                                                                                                     |
| Finish, save and replay · `App/SharedSessionRecorder.swift:92–142`, `App/CameraScreen.swift:460–546,550–579`                                                                                         | The first thing after stop is a flat 220 pt replay card. Model replay can show just the first JPEG. Drop Capture, duration subtitle, Train on phone and Done from this overlay. Match the camera pose into an interactive local mesh immediately, draw a slim reconstruction arc around the cube, use close to return home and keep the same tile alive in Captures. A red local file icon opens recoverable evidence without promising cloud readiness.                                                                                                                               |
| Library and detail · `App/HomeScreen.swift:46–125,194–232,396–446,588–650`, `App/Support/CapturePreview.swift:7–33`                                                                                  | Each refresh rebuilds rows, reads manifests and fetches remote records serially. A single unavailable row can end polling. Model thumbnails load full JPEGs. Cache small downsampled posters outside the archive. Use a two-column gallery grouped by place and date, one selected tile with a slowly orbiting model, stills for the rest, and independent retries only for visible pending work. Replace Captures, Scan, No scans yet, Unavailable, View 3D, View splat, Open on globe and share labels with icons. Keep names and dates. Use an empty viewfinder that opens capture. |
| Upload and sharing · `App/CameraScreen.swift:477–526`, `App/Support/CaptureUploadQueue.swift:110–212`, `Modules/Capture/Sources/Capture/Archive.swift:48–127`                                        | Post-scan upload waits for thumbnail work. Building another full archive competes with local modelling for disk. Enqueue from durable publication, preflight space, stream or reuse immutable parts and reconcile by acknowledged bytes. Separate a local check, cloud ring, paused bars and retry arrow. Use a location pin or key when blocked. Keep numerical percent only during transfer. Use separate media, raw-folder and diagnostics icons with explicit selection.                                                                                                           |
| Cloud refinement · `App/HomeScreen.swift:234–278,345–372,408–410,525–562`, `App/Support/CaptureStatus.swift:18–36`                                                                                   | Model confirmation currently suppresses the cost shown for splats. An inactive cube gives no hint whether more views or connectivity are missing. A ready update can open a viewer unexpectedly. Put the current estimate directly on one explicit paid action, preserve cancel and never run it automatically. Show missing-view wedges, cloud-off or a real stage ring. When ready, light the cube and let the user open it. Remove server errors, step prose and Retry connection from the canvas.                                                                                  |
| Native viewer · `App/ScanViewer.swift:36–94,100–144,195–211,272–325`, `App/Support/ViewerSource.swift:11–26`                                                                                         | GLB uses a different camera controller from the Metal mesh. Temporary downloads are removed, and splats download even on a cache hit. Keep an asset cache keyed by result identity and alignment. Use one orbit, pan, pinch and double-tap focus model. Preserve target and framing while switching LiDAR, phone texture and cloud. Expose cutaway only for aligned geometry. Keep the icon-only close, focus, source and retry controls.                                                                                                                                              |
| Splat training and in-place viewing · `App/TrainingScreen.swift:145–260,275–356`, `App/Support/TrainingExperience.swift:66–87`, `App/TrainingModel.swift:268–306`                                    | A PSNR heuristic looks like measured Sharpness. Remove Your scan, On your phone, Bring it to life, Finding the details, Looking good, thermal advice, reassurance and cloud retry sentences. Use a progressively resolving preview, two quality glyphs, real progress, thermal pause, play, retry and cancel. Show phone or cloud as a source selector and press to compare camera with the registered result. Disable in-place if tracking origin changed. Retain the Simulated badge and paid confirmation.                                                                          |
| Globe and epochs · `App/HomeScreen.swift:657–701`, `Modules/Globe/Sources/Globe/GlobeView.swift:55–130,159–229`, `CesiumGlobeView.swift:212–215`                                                     | The globe can begin as a list, connecting text or a full-screen error. Model route is nil at `App/HomeScreen.swift:633–635`. Start with cached terrain and the latest placed scan. Tap a footprint to open the native result, scrub a thumbnail strip to compare dates, return to the exact camera. Replace Globe unavailable, Scan pending, Connecting, No sites yet, No scans yet, Retry, Refresh, Scan, Open scan and Done with state glyphs. Keep names, dates, uncertainty and mandatory map attribution.                                                                         |
| Ask, selection and answers · `App/CameraScreen.swift:55–68,107–138,337–384`, `App/CameraActions.swift:589–701`, `Modules/ARAnswer/Sources/ARAnswer/EntityCard.swift:28–64`                           | Recording and questions compete for the shutter location. A first short press can finish before voice is ready. Use a press ripple, live waveform, selectable subject halo and one answer card attached to the surface. Replace Clear all, Preparing voice, Listening, Release to ask, Connecting, No answer, Pin and Ask with controls or state changes. Keep actual transcript and answer, species and measured extent. Move confidence and Latin name to expanded detail. Preserve a meaningful hazard designation.                                                                 |
| Settings, TestFlight and diagnostics · `App/HomeScreen.swift:707–798`, `App/DebugMenu.swift:87–161`, `App/TrainBenchmarkScreen.swift:14–75`                                                          | The normal form exposes a server address, editable token and preview internals, while 4K video changes Model format selection. Use two miniature capture previews to pick the engine, a video glyph, a preview swatch and a key/account sheet. Keep secure entry and explicit sign-out. Replace Saved and Sign-in failed with a check or red key. Keep URLs, provider lists, probe results, benchmark parameters and standalone Voice, Router, Perception and ARAnswer test screens behind Testing. Keep simulated provenance visible.                                                 |

## Engine plan

### Shared contract first

Persist a per-device `model.engine` enum with `triangles` as the migration
default and `area` as the second choice. Expose two visual choices in Settings,
a wireframe triangle and a framed patch. Show the active glyph on the Model
shutter. Freeze it in each session header. Probe `PhotogrammetrySession.isSupported`
and `ObjectCaptureSession.isSupported` separately from ARKit capabilities.
Disable unsupported choices with accessible reasons. Never replace a user's
selection silently. Only one engine owns camera and motion at a time.

Create a single serial reconstruction owner outside SwiftUI. Persist input
identity, source engine, state, progress, output URL and errors under
`ScanData/<id>/`. Stop camera work before reconstruction. Give the viewer a
local preview as soon as a scan closes. Queue reconstruction immediately after
raw publication, independent of sign-in, upload or cost confirmation. Handle
cancel, low disk, thermal pressure, foreground loss and relaunch. Reopen the
same inputs and supported checkpoints or restart a derived job cleanly. Keep
raw input immutable across failure, quality comparisons and result deletion.

Use local RealityKit photogrammetry with object masking off for area scenes.
Request a temporary USDZ with `.modelFile(url:detail:)` and `.reduced`, the
[documented iOS detail level](https://developer.apple.com/documentation/realitykit/photogrammetrysession/request/detail).
Observe outputs before processing. Persist real progress, skipped samples and
request errors. Validate the finished file, then atomically rename it. Do not
offer unsupported desktop quality levels. No generative reconstruction, hole
invention or splat training is part of this flow. Apple's implementation is
opaque. Its public API does not certify that every internal stage is ML-free.

### A · Guided triangles

1. Keep `SharedSessionRecorder`, `MeshScan` and the v2 inventory. Prefer the
   [recommended high-resolution format](https://developer.apple.com/documentation/arkit/arsession/capturehighresolutionframe%28completion%3A%29).
   Test optional 4K coexistence on each device. If it compromises stills,
   make the user choose before start. Keep every returned full-size JPEG,
   shutter and preview calibration, ISO, exposure, depth and confidence,
   gravity-aligned poses, tracking, anchor history, locations, optional video
   and all rejection measurements. The current JPEGs are encoded sensor
   images, not original Bayer data. Add a metadata allowlist from
   [ARFrame EXIF](https://developer.apple.com/documentation/arkit/arframe/exifdata)
   for lens and orientation. Keep raw archives valid for the cloud reader.
2. Build a lazy, bounded sequence of
   [PhotogrammetrySample](https://developer.apple.com/documentation/realitykit/photogrammetrysample)
   values with stable IDs mapped to JPEG indices. Decode in native sensor
   orientation. Set metadata and camera-space gravity. Convert shutter depth
   into [Float32 metres](https://developer.apple.com/documentation/realitykit/photogrammetrysample/depthdatamap).
   Verify intrinsics, crop and orientation. If only adjacent depth exists,
   unproject it, transform through world to shutter coordinates, z-buffer and
   reject occlusions and low confidence. Omit unverifiable maps. Never stretch
   a 16:9 depth image onto a 4:3 still. Keep original poses and confidence
   separately. The public custom sample does not expose writable camera poses.
3. Feed the lazy sequence to `PhotogrammetrySession`. Compare reconstructed
   poses with the ARKit trajectory where available. Show native-space USDZ
   immediately. Enable world overlay, metric comparison and cutaway only after
   testing scale, axes and placement against independent measured features.

### B · Apple area

1. Release the ARView session and replace its surface with `ObjectCaptureView`
   driven by a single `ObjectCaptureSession`. Provide empty, writable original
   and [checkpoint directories](https://developer.apple.com/documentation/realitykit/objectcapturesession/configuration-swift.struct).
   Start, wait for ready, hide the object reticle and call `startCapturing()`
   directly, skipping `startDetecting()`. That is Apple's
   [area-mode entry sequence](https://developer.apple.com/videos/play/wwdc2024/10107/).
   Reuse system feedback and camera-pose review. Verify any OS-owned copy
   on the target SDK. Do not cover the system preview with a second AR mesh.
2. Journal state changes and image inventory as files arrive. Call `finish()`
   and wait for `.completed` before reconstructing. Preserve the exact HEIC
   originals, companion files, scan-pass identities, session state and
   checkpoints. Read available camera, gravity, calibration and depth fields via
   `PhotogrammetrySample(contentsOf:)` for inspection. Do not promise the
   continuous ARKit stream, custom triangles, optional 4K video, or confidence
   data that this engine may never expose. Capture app-owned timestamps and
   permitted location separately.
3. Use the original images directory and compatible
   [reconstruction configuration](https://developer.apple.com/documentation/realitykit/photogrammetrysession/configuration-swift.struct)
   with the captured checkpoints. Design a versioned area archive with safe
   flat member IDs, a logical-path index and exact sizes. Extend reader,
   archive, upload negotiation and worker routing together before enabling
   upload. Retain locally on older servers. Never forge a v2 depth timeline
   or destructively convert the only HEICs.

### One result surface and release criteria

Extend `ViewerSource` to choose a local USDZ, cloud GLB, cached splat or
LiDAR fallback. Use RealityKit to open USDZ in the native viewer. Normalize
orbit targets from bounds until a verified registration exists. Keep the
camera still when a better aligned source takes over. A tap switches back
to raw geometry. Share the selected result independently of raw export.

Before rollout, run the same measured wall, room loop, textured outdoor patch
and low-texture subject through A and B in both directions. Record time to
first interactive geometry and to USDZ, returned and credited views, visible
area, residual pixel slip before and after closing the loop, scale error,
dropped samples, storage amplification, peak memory and thermal state. Inspect
fine text, thin edges, holes and occlusion, including a blind comparison
with the cloud result. Interrupt at shutter, finalization, upload and
reconstruction, then relaunch offline and verify every committed file.
Check VoiceOver, Reduce Motion, denied permissions, no network and no account.
Ship no quality or timing claims until these phone measurements exist.
