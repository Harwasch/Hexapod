# Hex capture bundles

## iPhone session journal v1

This journal is additive to both bundle versions. Each new scan includes
`session.jsonl` and `session.bin` as flat inventory members. Model also writes
`shutters.bin`. The normalizer accepts the journal pair together and treats
the sensor payload as opaque. None of these files becomes a reconstruction
input implicitly. Ship the reader before shipping new archives.

Each newline commits one UTF-8 object with `version: 1`, `elapsed` in seconds
since the scan began (scans before 2026-12-27 carry raw device `uptime` instead)
and an `event` object with one tag. Associated values use Swift
Codable keys, including `_0` for an unlabeled first argument. For example,

```json
{"version":1,"elapsed":0.4,"event":{"frame":{"index":0,"time":901.2}}}
{"version":1,"elapsed":5.5,"event":{"finish":{}}}
```

Read in file order. Sensor `time` is monotonic ARFrame seconds. Use the first
committed frame's `time` as the origin for the relative timestamps in
`frames.jsonl` and `stills.json`. Session result frames use absolute ARFrame
time. The fixture uses its replay clock. A span is a byte `offset` and
`bytes` length. Writers append the payload before its referencing line.

| Event                       | Contents                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `start`, `meshEnabled`      | Device identifier, Model and video Booleans, date in seconds since 2001-01-01 UTC, then whether mesh reconstruction was enabled at admission.                                                                                                                                                                                                                                                                                                                                                                                              |
| `frame`                     | Index into `frames.jsonl` and sensor time. The indexed row is the pose, intrinsics, image dimensions, tracking state, shutter in seconds, bias in EV, ISO, gains and references to raw depth and confidence as available.                                                                                                                                                                                                                                                                                                                  |
| `drops`, `skipped`          | Totals for missing depth and full ingress at stop. Timed reasons include pre-origin tracking, codec backpressure and insufficient novelty before requesting a still.                                                                                                                                                                                                                                                                                                                                                                       |
| `anchors`                   | Time, `changed` as alternating UUID and pose entries, and an array of removed IDs. Each pose has three basis columns `x,y,z` and `origin`, each a three-number array. Transform anchor-local metres into ARKit world metres. Apply deltas in order.                                                                                                                                                                                                                                                                                        |
| `mesh`                      | Time, anchor UUID and `ply` span in `session.bin`. Binary little-endian PLY in local coordinates with Float32 XYZ vertices, triangle lists of three UInt32 indices and one UInt8 classification per face. Reuse geometry until replaced or removed.                                                                                                                                                                                                                                                                                        |
| `request`                   | `_0` holds time, manual flag, camera origin, estimated still focal length in pixels, gyro magnitude in rad/s, translation speed in m/s, centre distance in metres and preview shutter seconds when available. `prediction` is estimated smear in pixels. `cells` counts distinct novel cells up to the admission threshold. `surfaces` spans the depth-confirmed candidates in `session.bin`. Each 40-byte record packs 16 UUID bytes in network order, then local position XYZ and facing normal XYZ as six little-endian Float32 values. |
| `sensor`                    | Sensor time and spans in `shutters.bin`. `rejectedJPEG` preserves a returned but rejected image. An accepted image lives only in its numbered JPEG. Optional shutter `depth` and `confidence` spans use HXDP at the given width and height. Spans without the magic contain legacy Float16 metres or UInt8 confidence. Both dimensions are zero if unavailable. World gravity is negative Y. Apply the inverse camera rotation for a camera-space direction.                                                                               |
| `result`                    | `_0` holds the shutter frame and pixel format when returned, measured `edgePixels`, optional numeric error code, actual `gained` cells and outcome. Outcomes are `accepted`, `captureError`, `tracking`, `resolution`, `exposure`, `texture`, `blur`, `novelty` or `writer`. Missing measurements stay absent. The index is the next accepted JPEG index and can repeat after rejection.                                                                                                                                                   |
| `finish`, `saving`, `saved` | Stop nominations, drain a pending shutter and writes, seal the log, then publish the manifest. Only the atomic manifest proves publication.                                                                                                                                                                                                                                                                                                                                                                                                |
| `error`, `upload`, `limit`  | Stage and categorical or numeric code, transfer state or bounded stream name. No credentials, URLs or server response bodies.                                                                                                                                                                                                                                                                                                                                                                                                              |

Preview admission targets 15 Hz with video and 5 Hz without, with no
catch-up. V1 pairs every recorded frame with raw depth and confidence. Model
retains the same pair at 5 Hz. Both require raw confidence for admission.
During tracking loss, recorded rows after the origin retain the actual state.
Mesh work admits one frame at a time at up to 12 Hz, limited to 512 nearby
anchors. Geometry samples changed sources at up to 1 Hz. A still is nominated
at most once per second. The high-resolution callback has a separate slot.
Its actual pose, calibration and exposure determine credit. Shutter EXIF takes
precedence when present. Exposure is never synthesized from the requested plan.

The journal budgets are 32 MiB JSONL (the last quarter reserved for decisions
and transitions), 256 MiB each for mesh and candidate binary records, and
1 MiB for the local `lifecycle.jsonl` continuation. A `limit` row identifies
sample truncation. Replay refuses to assert a full history across that boundary.
Frame files, JPEGs, video and shutter media have separate storage costs.
A single file must fit the USTAR limit of less than 8 GiB. A full disk can
still prevent new writes. Model shutter rejects consume real space.
Treat raw archives as sensitive, including rejected images and location.

After inventory publication, save and upload changes append inside the local
directory to `lifecycle.jsonl`, outside the immutable archive. Read this file
after the session log when available. Upload transport state remains in
`Uploads/<id>/upload.json`. A process kill can leave a final partial line or
an unreferenced payload. Recovery reads complete lines, preserves the original
files, rebuilds the local viewer mesh from the last surviving anchor snapshots
and lists directories containing `frames.jsonl` without a manifest. These get
a red icon and remain local. This also exposes older stranded recordings.
Unfinished video fragments may be unplayable. Missing samples cannot be restored.
An empty Model still set cannot produce a valid v2 archive. The same red icon
and raw retention apply. A valid short capture with 1–10 stills can upload but
cannot request refinement.

### Linux replay

From the repo root on HWGeekom, run the synthetic room walk, correction,
blur burst, pending shutter and failed write with the disk journal and the
same admission, projection, coverage, table and publication code used by Hex.

```bash
source ~/hw-tools/swift/env.sh
export TMPDIR="$HOME/.cache/tmp-ios-mesh" HEAVY_CPUS=4
mkdir -p "$TMPDIR"
heavy swift test --package-path apps/ios/App --jobs 2 --disable-sandbox --no-parallel \
  --scratch-path "$TMPDIR/Replay" --filter 'replayWalk|replaySessionDirectory'
```

Set `HEX_REPLAY_DIRECTORY` to an unpacked synthetic session to check its
recorded decisions. The harness checks frame/depth pairing and replays from
the actual nominated surfaces and measured edge width. It does not decode
HEVC, estimate edges from lossy JPEGs or execute Metal. Separate luma tests
use native steps, ramps and diagonal edges. On phone verify actual shutter
formats, edge distributions, table uploads, correction timing, codec recovery,
thermal load and sustained storage rates.

## Model captures (v2)

The existing flat USTAR upload carries `mode=model`, `version=2`,
`stillLog=stills.json` and an optional `video=rgb.mov`. The client announces
`metadata.bundleVersion=2` when starting the multipart upload. The API accepts
both `2` and `2.0` in this numeric metadata field and checks
the immutable version on resume and schedules `model-reconstruct` on the existing
processing route. The upload queue and explicit cloud processing controls are
shared with v1. On dual captures the phone can train a splat from the video.

`frames.jsonl` retains the tracking and depth timeline. With video it follows
the HEVC samples. Without video it follows the depth samples. Both store raw
depth with confidence at about 5 Hz. The optional `mesh.ply`
contains the latest classified LiDAR triangles in world coordinates.
`stills.json` is an ordered array of `{file, blurPixels, frame}` records. Each
`frame` uses the v1 row-major ARKit pose, pinhole intrinsics and exposure
fields, with an independent zero-based index and seconds since the start of
the depth timeline. The phone encodes each full-resolution frame as an sRGB
JPEG at quality 0.95. Size varies with detail and sensor noise. The files use
unrotated sensor coordinates and names such as
`still_00000000.jpg`. The first still may be later than zero.

The automatic shutter requires eight distinct incomplete 5 cm cells per
exposure. The manual shutter bypasses this count. Both require normal tracking,
a recorded depth origin and a measured edge width under two sensor pixels.
Model locks the shortest metered exposure down to 1/250 s using the format's
ISO range. Gyro and camera speed inform diagnostics. New captures store the
median width of strong luma edges across sampled tiles in `blurPixels`.
Older captures used a motion estimate under 1.5 pixels. The measurement
still needs validation on phone imagery.

Coverage independently requires at most 1 mm per sensor pixel at the surface.
At a focal length of 2830 pixels and 2.5 m head-on this is 0.88 mm/px. An
edge two pixels wide there spans 1.77 mm, so the sampling target alone
does not guarantee resolving a 1 mm feature. Three qualifying exposures,
one within 25° of the first surface normal and a pair separated by at least
15°, turn the edge green. Incidence is limited to 60°.

Use at least eleven stills. Normalize reserves the midpoint of each of
approximately ten equal groups per hundred images, retaining at least ten
training images. The CPU pose step reuses the fixed ARKit baseline and the
gated 4.2 bundle adjustment with a shared OPENCV lens. Inspect
`poses/poses.json` for the actual acceptance decision. Only the training images
are undistorted and passed to OpenMVS. The mesh stays in the capture frame.

Deploy the pipeline with its dedicated `run_stage_mesh_l4` function before
enabling the recipe in a worker. Test the isolated build with
`modal run --detach infra/modal/mesh_image.py::check`. This builds the image
and checks the executables without a GPU. The six-hour stage limit allows
twice a provisional three-hour budget per stage for a small scan. Actual
throughput and memory limits are unmeasured. Check the forecast and spend
before running a capture. The full stage timeout can exceed $5.

For a separate test, `heavy modal run --detach infra/modal/mesh_smoke.py::smoke`
generates a 30-view synthetic orbit on one L4 with no object storage credentials.
It runs the recipe and up to two rounds of edits, with a 40-minute limit for a
20-minute forecast, no retries and a single container. Check current rates and
`modal billing report --for today` before starting. Monitor the detached run to
completion. The synthetic test exercises the file formats and scoring path.
It cannot measure iPhone reconstruction quality.

For local tests, put Blender 4.2 and gltfpack 1.3 on PATH. Run
`heavy tools/pipeline/.venv/bin/python -m pytest -q tools/scan-to-scene/test_scene.py`
after syncing the pipeline project. This needs no GPU or model downloads.

[RealityScan terms](https://www.realityscan.com/eula) make the download a
licence decision. This implementation uses [OpenMVS](https://github.com/cdcseacave/openMVS/tree/v2.3.0)
instead. The material estimator is
[Marigold IID Appearance](https://huggingface.co/prs-eth/marigold-iid-appearance-v1-1)
under OpenRAIL++, as [CHORD](https://github.com/ubisoft/ComfyUI-Chord) is
research-only. Check applicable terms before distribution or service deployment.
Atlas tiles are processed at native resolution with overlap. The high-to-low
tangent normal bake uses the measured geometry.

The native viewer fetches `GET /api/v1/captures/{capture_id}/model.glb`.
The mesh step also stores a packed `scene/scene.blend`, `scene/lod{0,1,2}.glb`
for Three.js with MeshoptDecoder and KTX2Loader, and the evaluation log under
`scene/scores/`. For iterative edits use the [Blender skill](../tools/scan-to-scene/SKILL.md)
with the native GLB and private normalize holdout. The API does not register a
mesh-only capture as a globe splat.

## Splat captures (v1)

M1 owns `apps/ios/Modules/Capture` and `apps/ios/Modules/Upload`. Both are local
Swift packages. They use Swift tools 6.0 and `.iOS("26.0")`: PackageDescription
makes the equivalent `.iOS(.v26)` spelling available only at tools version 6.2.
The pure code also supports macOS 13 and Linux. No app UI is included.

## Existing pipeline and integration

The existing twin-api capture routes create a `captures` row, register source
files in `capture_files`, return windowed S3 multipart PUT URLs, and complete
uploads from the returned ETags. Bytes go directly to private R2/MinIO, not
through Fly. The `/captures/{id}/process` route creates a `jobs` row. The Fly
capture worker claims its lease, downloads the source into the `upload` artifact,
and executes `photo-reconstruct`. These are distinct from the separate Worlds
worker and the robot mission `scan_requests` table.

For ordinary videos, `ffmpeg_frames` extracts native frames and applies the
recipe's selection/deduplication settings. COLMAP estimates camera poses; the
pose backbone can estimate a subset first and then register the remaining
images. The Modal CPU image runs pose processing; Modal's GPU stage trains from
the resulting `frames` and binary COLMAP `poses` artifacts. Quality, placement,
tiling, and catalog registration follow. `tools/captures` supplies packing and
capture utilities, and the worker uses `tools/pipeline` through its existing
bridge. This change adds neither another worker nor another training path.

A bundle travels as one **uncompressed USTAR archive**, named `capture.hexcap`,
with content type `application/x-hex-capture`. Its storage key uses the existing
private `captures/{captureId}/source/{fileId}/...` layout. Its capture kind is
`video`, with `metadata.bundleFormat: "hex-capture-v1"`; no enum or database
migration is needed. New processing explicitly sets `capture_bundle: true` on
normalize and pose. Ordinary video processing and its recipe defaults are
unchanged.

The bundle normalize branch validates the archive, extracts **every** RGB frame
at its native dimensions without rotation, scaling, deduplication, or selection,
and checks the decoded count and dimensions against the log. It carries the
ARKit records in `frames_meta.json`. The bundle pose branch writes per-frame
PINHOLE calibration and known poses, using COLMAP's actual database image IDs,
then matches features sequentially and triangulates at fixed poses. It refuses
an empty point cloud, missing cameras, or altered poses. It produces the same
binary COLMAP model the existing trainer consumes. ARKit gravity and metric
scale are preserved through placement; geolocation comes from the bundle's CoreLocation fixes by default. An optional
existing site supplies its coordinate frame through the existing site context.
Heading remains arbitrary unless provided through existing placement controls;
local ARKit coordinates are not GPS.

All raw observations remain in the archive and **every RGB frame** stays in
normalize's outputs, including limited/unavailable tracking. Only frames whose
`trackingState` is exactly `normal` enter COLMAP feature extraction (via
`--image_list_path`), matching, pose seeding, and fixed-pose triangulation.
Original frame indices/names are preserved across gaps. Pose requires
`min_tracked_frames` normal frames (default 10, with an absolute minimum of 2);
otherwise it reports `capture bundle has N of M frames with normal ARKit tracking;
at least K are needed`. The registration check covers only those normal frames.
`poses.json.tracking` records `total`, `normal`, `excluded`, and `excludedByState`;
stage metrics include `excluded` and JSON-encoded `excludedByState` counts, such as
`limited:initializing` and `limited:excessiveMotion`. LiDAR
points are not yet used as training seeds; their full recorded depth and
confidence remain available for a later implementation.

## Folder and manifest

All files are flat, case-sensitive ASCII names using letters, digits, `.`, `_`,
and `-`, fewer than 100 bytes. No paths, directories, symbolic links, hard links,
sparse files, duplicate archive members, or undeclared files are accepted.

```text
manifest.json
frames.jsonl
location.jsonl     (optional)
capture-info.json (optional app metadata)
rgb.mov
depth_00000000.f32z
depth_00000000.u8z
...
```

`manifest.json` is written atomically **after** AVAssetWriter successfully
finishes. An interrupted/failed recording has no finished manifest and cannot be
archived by `CaptureArchive.write`. Keep its partial directory for diagnosis or
explicit user deletion.

```json
{
  "version": 1,
  "format": "hex-capture",
  "device": "iPhone16,1",
  "startedAt": "2026-11-16T12:00:00Z",
  "frameCount": 1,
  "depthFrameCount": 0,
  "smoothedDepthFrameCount": 0,
  "video": "rgb.mov",
  "frameLog": "frames.jsonl",
  "files": [
    { "path": "frames.jsonl", "bytes": 312 },
    { "path": "rgb.mov", "bytes": 12345 }
  ]
}
```

The example byte sizes are illustrative; every actual size must match. `files`
includes every payload file, excluding the manifest itself. Counts distinguish
raw and smoothed depth availability. Limits reject an entire bundle, never
subsample it: 128 GiB total expanded archive bytes, 64 MiB manifest, one million
frames, 16 KiB per frame/location-log line, and one million location fixes. The Swift USTAR writer limits each member to
less than 8 GiB (USTAR's size field); longer recordings must finish a bundle
before reaching that bound. The archive duplicates the folder's bytes locally,
and Upload retains another private archive copy until the app deletes it.

`capture-info.json` is optional app metadata (for example `siteName`, `siteID`,
and `duration`). The app writes it before finalizing the bundle, so it must appear
in `files` with its exact byte size. Its fixed filename is its implicit reference;
it needs no additional manifest field. It must contain a UTF-8 JSON object of at
most 64 KiB. Reconstruction validates but does not interpret its fields. Older
bundles without it remain valid; other unreferenced inventory files remain invalid.

Validation reports the `frames.jsonl` line count and manifest `frameCount`, plus
sorted lists of unreferenced inventory files and references missing from the
inventory. Filename lists show at most ten names and the number omitted.

## Frames, clocks, and coordinates

`frames.jsonl` has one UTF-8 JSON object and newline per delivered ARFrame, in
video presentation order. `index` is consecutive from zero. `timestamp` is
seconds on ARKit's monotonic clock **relative to the first recorded frame**;
it starts at zero and strictly increases. It is also the timestamp submitted to
AVAssetWriter. `startedAt` is UTC wall-clock recording start, not a replacement
for the monotonic clock or a claim of submillisecond UTC synchronization.

```json
{
  "index": 0,
  "timestamp": 0,
  "transform": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
  "intrinsics": [1000, 0, 960, 0, 1000, 540, 0, 0, 1],
  "imageWidth": 1920,
  "imageHeight": 1080,
  "trackingState": "normal"
}
```

Matrices are **row-major serialized**, despite Apple's SIMD matrices being
column-major in memory. `transform` is a rigid camera-to-world 4×4 matrix in
metres. World coordinates are right-handed, gravity aligned, +Y up. Camera +X
is right, +Y up, and its optical direction is −Z. `intrinsics` is the 3×3 pinhole
matrix for the original, unrotated `capturedImage` dimensions. Pixel coordinates
have their origin at the top left, +X right, +Y down. No device-display orientation
or portrait transform is applied to the movie.

For `T_cw = [R_cw | C]`, define `D = diag(1, -1, -1)`. COLMAP's camera has +Y down
and +Z forward, so:

```text
R_wc = D R_cwᵀ
t_wc = −R_wc C
p_colmap = R_wc p_world + t_wc
u = fx x/z + cx
v = fy y/z + cy
```

The world basis stays unchanged. Flip **camera axes after inversion**, not the
world axes. COLMAP quaternions are Hamilton `(w,x,y,z)`. The inverse is
`R_cw = R_wcᵀ D`, `C = −R_wcᵀ t_wc`. Tests cover identity, translation, quarter
turns, half turns, off-axis points, pixel agreement, and quaternion round trips.
Normal-tracking poses use a bounded nearest-rotation correction. ARKit's float32
matrices are serialized as Doubles, which preserves float32 drift rather than
restoring an exact rotation. For `trackingState == "normal"`, the parser requires
finite 4×4 entries, positive determinant, `max(abs(RᵀR − I)) <= 1e-3`, and
`max(abs(lastRow − [0,0,0,1])) <= 1e-6`. Conversion projects the rotation onto
SO(3) by SVD/polar decomposition (`U diag(1,1,det(UVᵀ)) Vᵀ`), then uses that
rotation for both COLMAP seeding and fixed-pose verification. Camera centres
remain unchanged; the accepted homogeneous-row drift is treated as `[0,0,0,1]`.
Every conversion uses the correction, including poses loaded from older frame metadata.

These are input precision bounds for float32 pose drift, not reconstruction
accuracy thresholds fitted to one machine. The synthetic phone-like regression
uses prescribed rotation drift rounded through float32, measuring approximately
`1e-6`–`1e-4` maximum orthonormality error, with `2e-7` homogeneous-row drift.
Scale 1.1 has error 0.21 and shear 0.02 has error 0.02; both are rejected,
as are reflections, nonfinite values and excessive homogeneous-row error.
The 2026-11-22 production failures establish that the previous strict check
rejected phone bundles; no real-device error distribution has been measured here.
The `1e-3` envelope is an explicit conservative input policy, not a claim about
measured device accuracy. A rejected normal transform reports the frame index
and measured orthonormality, determinant and homogeneous-row diagnostics (or
shape/nonfinite error when those measurements cannot be computed).

For `notAvailable` and `limited:*` tracking, transform validation requires only
finite entries and 4×4 shape. Identity, zero and degenerate startup transforms
remain stored and never enter posing. Original transforms for every tracking
state remain unchanged in the archive and `frames_meta.json`; only downstream
conversion of normal poses applies the rotation correction. All other archive,
frame, timestamp, intrinsics, image and depth checks still apply.

### Depth and confidence

Each optional `depth` reference names `file`, `confidence`, `width` and `height`.
New recordings keep ARKit's raw scene depth, the input used by the full-resolution
photo stage. The smoothed preview can still guide the blur cue. New frame logs
omit `smoothedDepth` and set `smoothedDepthFrameCount` to zero in the manifest.
Existing recordings may have both references. Depth stays in metres in the
original sensor orientation, without resizing or row padding.

HXDP v1 wraps each raster separately. The 12-byte header uses little-endian
`<4sBBBBHH` in Python. Bundle and raster versions are independent.

| Offset | Bytes | Field        | Depth (`.f32z`)   | Confidence (`.u8z`) |
| ------ | ----- | ------------ | ----------------- | ------------------- |
| 0      | 4     | ASCII magic  | HXDP              | HXDP                |
| 4      | 1     | Version      | 1                 | 1                   |
| 5      | 1     | Type         | 1 (IEEE binary32) | 2 (UInt8)           |
| 6      | 1     | Byte shuffle | 1                 | 0                   |
| 7      | 1     | Reserved     | 0                 | 0                   |
| 8      | 2     | Width        | pixels            | pixels              |
| 10     | 2     | Height       | pixels            | pixels              |

One raw DEFLATE stream follows the header (Apple `COMPRESSION_ZLIB`, Python
`wbits=-15`). For N row-major pixels, the depth stream expands to four consecutive
N-byte planes, least significant byte first. Pixel i takes bytes i, N+i, 2N+i
and 3N+i. This preserves every Float32 bit including NaN payloads and signed zero.
Confidence expands directly to N bytes (ARKit low, medium and high are 0, 1 and 2).
The manifest records actual encoded member lengths including headers. Readers
check dimensions against the reference, enforce exact inflated sizes and reject
truncated streams and trailing bytes. Each dimension is 1–4096 and a compressed
member is bounded by the raw size plus one eighth of that size plus 128 bytes.
Legacy `.f16` and `.f32` members contain tightly packed little-endian samples,
with a separate packed `.u8` confidence map.

Run `uv run python scripts/bench_depth.py` from `tools/pipeline` for a four-minute
simulated scan at 5 Hz. The committed yard fixtures already have half-precision
samples, so the bench generates noisy Float32 planes and missing returns.
It times the Python reference encoder on the host CPU and adds nominal 55 Mbit/s
HEVC to the depth and confidence payloads. Timing excludes file I/O and bundle
validation. Use `--golden` to regenerate the small shared Swift and Python fixtures.

## Phone location and default placement

CoreLocation requests **when-in-use** permission and records delivered fixes during
recording. The containing app must supply `NSLocationWhenInUseUsageDescription`.
Manager and delegate access run on the main actor; writes run on the capture's
serial queue. Denied permission or unavailable GPS leaves location absent and does
not fail recording. The Codable model and log writer have no CoreLocation dependency
on Linux. No format-version bump is needed: older bundles omit these optional fields.

When fixes are delivered, `location.jsonl` is inventoried like any other payload,
and `manifest.locationLog` is `"location.jsonl"`. Each line is one observation:

```json
{
  "timestamp": 1800000000,
  "lat": 37.25,
  "lon": -122.1,
  "altitudeM": 100,
  "horizontalAccuracyM": 12,
  "verticalAccuracyM": 20
}
```

`timestamp` is Unix UTC seconds from CoreLocation, independent of ARKit's relative
clock. Coordinates are latitude/longitude degrees; altitude and accuracies are
metres as reported by CoreLocation. Negative accuracies are retained as invalid
measurement indicators. `manifest.location` is the full observation with the lowest
**positive** horizontal accuracy (first delivered wins ties), or absent if none is
usable. All logged fixes remain stored; the parser verifies this summary against
the log. A negative vertical accuracy prevents altitude from being used for placement.

Normalize writes all fixes to `frames_meta.locations` and the chosen fix to
`source_meta.location` in the existing video-location shape: `lat`, `lon`,
`altitudeM`, `accuracyM`, and `source: "capture-bundle-corelocation"`. It does not
invent per-frame EXIF fixes or GPS/ARKit alignment. The existing `exif_gps` stage
reads this capture location and accuracy, preserves ARKit metres/gravity, and
applies an existing site's frame when supplied. Video uploads are unchanged.

## Resumable protocol

The API base passed to Upload includes `/api/v1`. The app supplies the existing
write bearer token from its credential store; neither tokens nor signed PUT URLs
are saved in `upload.json`.

1. `BundleUploader` copies a completed `.hexcap` into its private persistent
   directory and atomically saves a client UUID before making any request.
2. `PUT /captures/bundles/{clientUUID}` with the existing `CaptureCreate` schema
   creates or recovers the capture. The UUID maps to a unique `hex-{UUID}` slug;
   a transaction advisory lock serializes first requests.
3. `PUT /captures/{id}/bundle-upload` with `filename: "capture.hexcap"`, its
   content type and byte count creates or recovers the single multipart file.
   A changed size, type, or conflicting upload is rejected.
4. Existing `POST /captures/{id}/files/{fileId}/parts` returns fresh presigned
   URLs and the server's part size. Each part is materialized as an on-disk file
   using bounded reads, then submitted through background URLSession in windows
   of up to 32 parts. No API Authorization header accompanies the storage PUT.
5. Each successful PUT's ETag is atomically persisted before continuing. On
   relaunch, reconnect the same background session identifier before querying
   outstanding tasks. Missing acknowledgments are safely retried at the same
   S3 part number; expired URLs are re-presigned. Errors remain retryable by
   calling `resume()` again. The archive is retained through completion.
6. Existing `/complete` receives the ordered ETags. A lost response is recovered
   by querying the idempotent bundle-upload endpoint for the completed file.
7. `POST /captures/{id}/process-bundle` queues or returns the same reconstruction
   job, including after it finishes. Explicit reruns use the existing job retry
   tools. Worker wakeup follows the existing committed-job behavior.

The app displays the greater of locally acknowledged bytes and the server's
reported part fraction. The API learns about progress when the client asks
for the next window. Only saved ETags let the client skip individual parts.
The cloud check appears after the API confirms storage.

Each failed upload attempt appends a local record to `upload-diagnostics.jsonl`
in the capture's upload directory. It includes the time, capture ID (local ID
before Begin succeeds), phase, part number when applicable, available HTTP
status or URL error code, and a filtered server message. Under Share, the
document icon exports this file separately from the capture media.

The bundle endpoints accept the write token or the scoped phone key.
OpenAPI and TypeScript contracts include the routes.
Archive validation runs in normalize before Modal pose/training dispatch, so
acceptance of a job means queued, not validated or reconstructed.

The app must retain one uploader per transfer, recreate it with the same private
directory/API base on launch, and forward the system's background-session
completion handler through `onBackgroundEventsFinished` before `resume`.
Deliver the completion handler on the app's main actor. The uploader waits for
ETag persistence and queued delegate events before invoking it. Control-plane
requests run when the app is active or receives a background wake; iOS does not
guarantee continuous execution, and force-quitting requires a user relaunch.
Upload does not own app lifecycle, Keychain, progress UI, or cleanup policy;
those remain M0/App integration responsibilities. Capture owns the location
permission request; the app supplies its usage description and camera permission.
`BundleUploader` explicitly defaults to `placement: .bundleGPS`: it reads the
bounded manifest from the owned archive and derives a `BundlePlacement`. Capture
creation sends `metadata.lat`, `lon`, `uncertaintyM`, and `locationAccuracyM` through
the existing API fields. Optional `siteID` also sends `siteId`; GPS still supplies
the offset in that site's frame. When GPS is absent, a selected site can supply
its frame origin. Without GPS or a site, starting the upload raises
`UploadError.missingLocation`, allowing the app to request a site selection.
Explicit placement remains available with `.explicit(BundlePlacement(...))`.
Placement and site are persisted for relaunch. ARKit supplies no geographic fix.

## Verification boundary

Run `bash tools/pipeline/test_swift_bundle.sh` from any directory in the checkout
to build the real local Swift Capture package and the App's `BackgroundWriter` /
`RecordingDiskWriter`, then validate their folders and archives with Python.
The script can source `~/hw-tools/swift/env.sh` on Linux; otherwise put Swift 6
on `PATH`. Python dependencies must already be installed (`uv sync` at setup).
The ordinary pipeline pytest suite also runs this test, skipping it when Swift
is absent from `PATH`. Builds use four jobs, `heavy` when available, no remote
dependencies, and explicit SwiftPM build/cache/config/security paths under pytest's
temporary directory. Set `TMPDIR` to a disk-backed scratch directory; the script
defaults to `.scratch/tmp` in this checkout. No build output belongs in git.

The harness stages an exact copy of the current App `BackgroundWriter.swift`
alongside a small `CaptureDetails` declaration, avoiding SwiftPM's restriction
against targets outside their package without source symlinks. It exercises 1, 18,
and 48 logical seconds through the real cadence, background queue, disk writer,
bundle writer, and archive writer, with and without capture details. The one-second case writes HXDP and the longer cases exercise legacy raw and
smoothed files. Depth and GPS are synthetic. Linux replaces finalized video with nonempty bytes:
this verifies bundle validation, not AVFoundation, ARKit, or video decoding.

Linux exercises Codable models, folder writing, USTAR layout, chunk planning,
chunk materialization, GPS log/summary round trips, default upload placement,
upload-state persistence, parser rejection cases, real
FFmpeg extraction on synthetic video, and pose math/database seeding. API tests
exercise the new route lifecycle using the existing PostGIS and moto fixtures.
They do not prove live R2 authorization or an iOS background upload.

**Device-only implementation is unverified:** Linux excludes ARKit and
AVFoundation code. Xcode must compile it under Swift 6, and an iPhone 15 Pro or
newer must verify camera and location permissions (including denial/revocation),
CoreLocation delivery and placement accuracy, LiDAR availability with the chosen 4K
format, color encoding, RGB/depth alignment, recording throughput, writer
backpressure, interruption, locked-device file access, and relaunch callbacks.
The App's shared-session recorder admits coherent packets at a **nominal 15 fps**
from the 60 Hz ARSession input. Admission and immutable-frame handoff run on a
dedicated serial delegate queue. A four-packet bound includes queued and active
work; capacity is checked before retaining/copying a packet. Missing raw
depth or confidence drops the whole input frame. HEVC encoding declares
15 fps expected input and disables frame reordering. Every accepted video sample
has exactly one `frames.jsonl` row, with the same relative ARKit timestamp, pose,
raw depth and confidence. The first successfully recorded sample is time zero.

The recording actor packs the sensor rows using their actual strides and encodes
HXDP off MainActor. Saturation or codec backpressure drops an entire packet
before conversion/video append. Such gaps preserve real timestamps and may reduce
the effective video rate below 15 fps; no duplicate frames or synthetic metadata are
inserted. Partial disk/codec failures prevent manifest publication. Stop first closes
ingress, drains accepted packets, finishes HEVC, validates its finalized sample
count against the accepted packet count, then publishes the manifest.

Normalize still decodes every frame and requires **decoded video count == JSONL
count**. This invariant is unchanged; 15 fps is an acquisition policy, not a new
bundle version or a restriction on older 60 fps bundles. The standalone legacy
`ARCaptureRecorder` is not used by the App; its older lossless delegate behavior is
not the shared-session capture contract.

COLMAP triangulation at fixed ARKit poses, real-device drift, the full Modal
training path, and production cloud delivery need a real capture acceptance
run. Synthetic math alone does not verify those. Nothing is deployed by M1.

Protocol references: Apple's [scene depth](https://developer.apple.com/documentation/arkit/arconfiguration/framesemantics-swift.struct/scenedepth)
and [video formats](https://developer.apple.com/documentation/arkit/arconfiguration/videoformat-swift.class),
and COLMAP's [known-pose reconstruction](https://colmap.github.io/faq.html#reconstruct-sparse-dense-model-from-known-camera-poses).

## App RGB compression budget

The shared-session `ScanRecordingWorker` builds `rgb.mov` settings through the
pure `CaptureVideoSettings` builder in the Capture package. HEVC is retained.
Its average bitrate is `min(width × height × 15 × 0.65, 55_000_000)` bits/s:
**26,956,800 bit/s at 1920×1440**, about 5.7 times the reported 4.7 Mbit/s default
in the 48-second capture. The 0.65 bits/pixel/frame budget deliberately spends
more bits on reconstruction texture than the default; it is an initial policy,
not a measured optimum. Larger formats cap at 55 Mbit/s, accepting fewer bits
per pixel: the 3840×2160 format records at 55 Mbit/s (~0.44 bits/pixel/frame). The writer retains expected input rate 15, maximum keyframe interval
15 (one second at nominal cadence), and frame reordering disabled. These existing
GOP/reordering settings are preserved; no independent quality gain is claimed for
them. Dropped packets can make the wall-clock GOP longer. `AVVideoQualityKey` is
omitted: support for quality-based control alongside HEVC average-bitrate control
is not assumed. The standalone recorder retains its previous video settings.

At the target rate, 48 seconds of RGB is **161.7 MB** (decimal) at 1920×1440 and
**330 MB** at 3840×2160. Average bitrate is not a hard byte ceiling: actual encoder output,
scene complexity and movie overhead need device measurement. Duration remains
user-controlled. For 720 depth packets at 256×192, the raw Float32 and UInt8
inputs total **176.9 MB** before HXDP. Encoded sizes depend on the scene. Budget phone space for the recording folder,
archive, uploader's retained archive copy and one upload part; RGB size alone is
not the storage requirement. Higher bitrate cannot undo exposure motion blur;
the exposure lock and slow-down cue below address that.

No upload or worker limits need raising for that example:

- `CaptureArchive` streams payloads in 1 MiB reads and requires each file to be
  less than 8 GiB (USTAR). It does not impose a smaller total archive cap.
- API bundle registration requires positive declared bytes, with no smaller
  bundle-size ceiling. `services/captures.py` uses 8 MiB multipart parts, growing
  them beyond 10,000 parts; the phone's `ChunkPlan` enforces that part-count limit
  and uploads one disk-backed part at a time. Archive bytes go directly to object
  storage, so they do not meet an API HTTP multipart-body limit.
- Pipeline validation caps total payload at 128 GiB and 1,000,000 frames. Those
  parser ceilings are not practical phone/worker storage budgets.
- The capture worker has a committed 20 GB volume and normally refuses new claims
  below 5 GiB free (`WORKER_MIN_FREE_GB`), cleaning finished work first. This is a
  claim-time guard, not a per-job reservation; archive, extracted bundle and decoded
  images still need room together. Long captures can exhaust storage.

Linux Capture tests cover bitrate arithmetic, orientation invariance and the cap.
An AVFoundation-conditional unit test checks the actual HEVC settings dictionary
without opening a device. It cannot execute on Linux. No macOS build or CI dispatch
is needed for this edit. Before release, an eligible iPhone/TestFlight build must
verify that HEVC accepts the settings, measure bitrate/file size on a textured
48-second capture, inspect codec/profile, cadence, keyframe spacing and decoding,
compare detail at matched motion/exposure, and check thermal behavior, writer
backpressure and finalized video/JSONL counts. Also complete a real bundle upload
and reconstruction; simulator or arithmetic tests cannot establish image quality.

## Sharp capture: 4K format, exposure lock and slow-down cue

The scan session asks ARKit for `recommendedVideoFormatFor4KResolution` (3840×2160,
16:9, 30 fps; frames are still admitted at 15 Hz). ARKit often delivers depth only once
tracking has initialized, so the probe (`FourKProbe`) counts only frames that carry depth:
ten whose depth aspect matches the image accept 4K. Depth of another aspect would map onto
the wrong pixels through normalized intrinsics, so it rejects 4K on this device for this
app build (`hex.capture.fourKFallback.<build>`, a later build tries again); no depth at all
within 3 s rejects it for that session only. Either way the session restarts in the
default 1920×1440 format. The manifest's optional `videoFormat` records what was used:
`{"kind": "4k" | "default", "width", "height", "framesPerSecond", "fallback"?}`, the size
landscape as `capturedImage` is stored, and must match the frames. `fallback` is the
probe's evidence, `{"reason": "noDepth" | "depthAspect", "imageWidth", "imageHeight",
"depthWidth"?, "depthHeight"?}`: what depth ARKit pairs with its 4K format, in case a 4:3
depth over a 16:9 crop can be mapped by crop later.

When a scan starts, after at least a second of metering, the primary capture device
(`configurableCaptureDeviceForPrimaryCamera`) holds its exposure (`ExposurePlan`). A metered
shutter at or under 1/250 s is locked as is. A longer one is shortened only as far as ISO
1600 (`noiseCeilingISO`, or the sensor's own maximum if lower) allows, never below 1/250 s
and never longer than metered: 1/60 s at ISO 200 becomes 1/250 s at ISO 833, 1/30 s at ISO
400 becomes 1/120 s at ISO 1600, and 1/30 s already at ISO 1600 stays. The splat learns
sensor noise as readily as blur, so the ceiling bounds it; the slow-down cue uses each
frame's actual shutter, so it tightens or relaxes with the exposure chosen. White balance
is locked. Both return to auto when the scan stops. The manifest's optional
`exposureControl` records `{"mode": "auto" | "locked" | "custom", "whiteBalance": "auto" |
"locked", "durationS"?, "iso"?, "shortfallEV"?}`, the last how much darker than metered the
held exposure is when the sensor's ISO range runs out.

Each frame may carry `exposureDurationS` (ARCamera.exposureDuration, in (0, 1] s),
`exposureOffsetEV`, `iso` and `whiteBalanceGains` (red, green, blue). All are
optional; older bundles omit them and stay valid.

While recording, the record button's ring shows predicted motion blur, from
consecutive ARKit poses: `blur_px ≈ shutter × fx × (ω + v / d)`, with `d` the confident
smoothed depth at the image centre (1.5 m otherwise). White below 1 px, amber to 3 px,
red and pulsing above. One pixel at 1/250 s is about 5°/s at the 4K focal length
(fx ≈ 2830 px) and 10°/s at 1440p (`MotionBlurMeter`).

The pipeline extracts frames larger than 1920×1440 as JPEG at ffmpeg `-q:v 2`, the
quality the ordinary video path trains from, instead of PNG: 720 PNGs at 3840×2160 are
~11–13 GB, beyond what the 20 GB capture worker holds beside the archive. 1440p bundles
stay PNG. A legacy 48 s 4K bundle is ~330 MB of RGB plus ~212 MB of depth, and the worker
peaks near 4 GB with the archive, the unpacked bundle and the JPEG frames.

Training at native 3840×2160 would lower the memory-bounded splat ceiling (L40S
11.8M at 1440p, 5.1M at 4K; `gaussian_budget.memory_ceiling`) and roughly triple the
time per step. Until a bench says otherwise, train 4K bundles with
`{"train": {"train_max_side": 2560}}` (2560×1440, L40S ceiling 9.7M).

## Optional scan photos for Real

On a v1 scan, **Upload scan photos** in advanced settings sets
`hex.scan.phonePhotos` (Boolean, default false). Set `HEX_PHONE_PHOTOS=1` on
both the API and worker to enable the server side. All other values disable it.
The first successful ordinary live segment registration advertises support.
Without both switches or without a live upload, the phone sends its usual
bundle. The v2 shutter path stays separate.

A background worker scores committed, normally tracked frames with raw
depth and confidence. It uses PhoneTrain's 160-pixel Laplacian score, a
rolling median blur gate, and strict peaks over two neighbours on each side.
Each pick must be at least 4 cm or 4° from every previous pick. The budget
refills at up to 200 views per four minutes, with at most two credits and a
350-view ceiling. The measured cost of alternating photos with depth limits
the refill rate. When fewer than 120 uploads are projected by four minutes,
the phone abandons photos for that scan. An early manual Stop or a link
slowdown can still leave a partial set. A busy encoder drops work.
ARFrame supplies a pixel buffer, so Core Image encodes the selected
unrotated camera buffer once as a full-size sRGB JPEG at quality 0.9.

The [live photo segment](live-protocol.md#optional-scan-photos) references
the original depth pair by frame index. No optional files enter the saved
scan. HEVC, the frame log and the normal archive upload still follow at Stop.

The `photo-mesh` normalizer accepts 120–350 complete photos. It checks
the JPEG hash, decoding, sensor orientation and dimensions, exact frame
metadata, tracking and depth references. Duplicate images or indices reject
the set. After focus and frame limits, photos must cover each fifth of
scan time and include at least 120 distinct views at PhoneTrain's relaxed
3 cm or 3° gates. Normalize orders the original JPEGs by frame index and
uses the archive's ARKit rows. It logs the selection or why video was used.
A bad optional set leaves no images in the video path. Required archive
integrity checks apply on both paths.

For a four-minute 4K scan at 55 Mbit/s, budget 1,650 MB of HEVC plus
actual losslessly compressed depth, confidence, logs and mesh. For example,
100 kB per depth pair at 15 Hz adds 360 MB. With 200 JPEGs averaging 2 MB,
the optional stream adds about 400 MB plus under 1 MB of typical sidecars
and USTAR framing. That example goes from about 2.01 to 2.41 GB before
other unchanged members, preview traffic and retries. These decimal units
are planning assumptions. Measure JPEG sizes, depth compression, thermal
load and completed photos per scan on device before rollout.

## Optional live preview export

A bundle may contain `livesplat.ply`, referenced by the optional manifest field
`"liveSplat": "livesplat.ply"` and included in `files` with its exact byte size.
The App no longer exports its live GPU preview. Its thumbnail comes from captured
video, and Ready details show the cloud-trained scan. Older/offline previews remain
accepted for bundle compatibility; any export must finish before the manifest is published.
The binary little-endian PLY stores ARKit world metres, float xyz/normals, SH DC,
opacity logits, log scales and Hamilton wxyz rotation, with at most 32,768 vertices.
Zero vertices is valid for the simulated renderer. The Python validator checks the
bounded header, vertex inventory, exact payload size and finite floats. Unknown or
unreferenced payloads remain invalid. Archives and the Swift writer preserve the file.
The reconstruction pipeline ignores this optional preview; it does not initialize
training or alter metric poses from it.
