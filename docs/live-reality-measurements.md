# Live Reality · room measurements

2026-12-19 · hwgeekom · Intel(R) Core(TM) Ultra 9 285H · Linux 7.0.0-38-generic

Loopback, Chromium at 1440 × 900, SwiftShader, LiveKit SFU. The simulated phone and the go2rtc synthetic RTSP camera run together. Each pin settles for 2.5 seconds before a 10-second window. Reproduce with `tools/live/bench/run.sh`.

## Latency in ms (p50 / p95)

The publisher stamps Unix ms before packing. The browser records data arrival and the return of the first Three.js render call after applying the packet. This includes frame scheduling and draw submission. Display scanout is outside the measurement. Both endpoints use the host clock.

| Preset | Topic | Count | Send to draw | Receive to draw |
| ------ | ----- | ----: | -----------: | --------------: |
| Idle   | pose  |   200 |      10 / 27 |          9 / 25 |
| Watch  | pose  |   600 |      15 / 17 |         13 / 16 |
| Live   | pose  |   389 |    103 / 295 |        97 / 291 |
| Live   | mesh  |    98 |    107 / 314 |       101 / 305 |
| Scan   | pose  |   389 |     91 / 222 |        86 / 219 |
| Scan   | mesh  |    96 |     88 / 230 |        84 / 223 |

## Received Mbit/s

Video uses the delta of inbound-rtp bytesReceived in browser WebRTC stats per subscribed track. Data counts application payload bytes by sending participant, including depth, control and timing. Transport overhead and background raw upload are excluded. The fixed camera sees a static scene. Encoder ceilings do not prescribe actual content rates.

| Preset | Sensor      | Video |  Data | Total |
| ------ | ----------- | ----: | ----: | ----: |
| Idle   | iPhone      | 0.072 | 0.004 | 0.076 |
| Idle   | Tapo · East | 0.002 | 0.004 | 0.006 |
| Watch  | iPhone      | 0.924 | 0.088 | 1.013 |
| Watch  | Tapo · East | 0.073 | 0.012 | 0.084 |
| Live   | iPhone      | 2.250 | 0.904 | 3.154 |
| Live   | Tapo · East | 0.360 | 0.013 | 0.373 |
| Scan   | iPhone      | 2.711 | 0.950 | 3.661 |
| Scan   | Tapo · East | 0.368 | 0.013 | 0.381 |

## T2 · Live build-up

2026-12-19 · hwgeekom · Intel Core Ultra 9 285H · Linux · CPU worker with four cores available · Chromium SwiftShader at 1440 × 900, 1×. Ten independent loopback scans with LiveKit, the simulated phone and the synthetic go2rtc camera. The viewer and worker joined before each scan. Both endpoints used the host clock.

| First draw      | p50 (ms) | p95 (ms) | Required (ms) | Passed |
| --------------- | -------: | -------: | ------------: | -----: |
| Projected photo |    596.5 |    1,062 |       < 2,000 |  10/10 |
| SPZ splat       |    5,103 |    6,373 |      < 30,000 |  10/10 |

Start at the simulated phone's first frame before rendering or encoding. Stop in Three.js `onAfterRender` for a textured patch with triangles or a Spark draw with active splats. This includes draw submission and excludes display scanout. The p50 is the median and p95 is nearest rank (the maximum here). Active counts grew in every scan, from a median of 13,258 at first draw to 26,371 when the test observed multiple tiles. The [2× photo](images/live-reality/keyframes.jpg) and [2× splats](images/live-reality/buildup.jpg) are from a separate run.

An earlier video-only trial missed the photo limit once at 4,043 ms. Another attempt failed during room startup before the first frame. The measured series above follows the [timestamp-paired startup still change](DECISIONS/0021-live-photo.md). No cloud or phone hardware measurements were taken.

```sh
cd apps/web
E2E_PORT=5282 HEAVY_CPUS=4 heavy pnpm --filter @twin/web exec playwright test e2e/scene-buildup.spec.ts --repeat-each=10 --workers=1
```

## T3 · Scan to observe

2026-12-19 · hwgeekom · Intel Core Ultra 9 285H · Linux · OpenCV 5.1.0 · PyAV 19.1.0 · CPU

**Simulated.** Two fixed mounts in the Run 1 room, 20 independent three-frame bursts per
mount. Translation is camera-centre distance in scene centimetres. Rotation is the
geodesic angle of the relative orientation. All 40 trials returned a pose. The maximum
errors were 0.175 cm and 0.0182° rounded up. Each trial passed **<2 cm and <0.5°**.

| Mount  | Translation cm p50 / p95 | Rotation ° p50 / p95 |
| ------ | -----------------------: | -------------------: |
| East   |          0.0487 / 0.1358 |    0.00883 / 0.01530 |
| West   |          0.0331 / 0.0524 |    0.00320 / 0.00737 |
| Pooled |          0.0399 / 0.1335 |    0.00564 / 0.01530 |

Reproduce from `tools/live` with `HEAVY_CPUS=4 heavy uv run python -m sim.tapo --trials 20`.
The command exits nonzero on a lost fix or any threshold miss. Seed 1621. The two mounts
are `sim.room.FIXED`. The solver sees rough starting positions perturbed independently
by ±16 cm per axis and ±5° Euler rotations, plus two yaw hypotheses. Truth is used for
image synthesis and scoring. Registration receives pixels, the textured mesh, candidates
and intrinsics. The baseline and test views share exact geometry and surface texture.
This excludes real reconstruction error, lens uncertainty and lighting changes beyond gain.

We used the [C210 v3 nominal field of view](https://www.tapo.com/en/product/tapo-c210-security-camera/v3/specs)
of 83° horizontal and 45° vertical to approximate a centred pinhole at 640 × 360.
Frames are supersampled 2× per axis, area-filtered, radially distorted (synthetic
k1 = −0.08, k2 = 0.02), gain scaled 0.85–1.1 and given independent 4 DN Gaussian noise.
H.264 uses 4:2:0, 15 fps and CRF 24–31. The solver rectifies using the supplied lens model.
The first trial series missed at 5.04 cm / 0.426° pooled p95. Under exposure change
the optical flow step retained just a small patch. Retaining the original SIFT constraints
through both refinement steps and scaling frame brightness fixed this on the same trials.

[Quality](images/live-reality/quality.jpg) and [Observe](images/live-reality/observe.jpg)
show the separate LiveKit/go2rtc integration test at 1440 × 900 @2×. The pixel residual
shown is inlier RMS, independent of the metric pose gate.

### Real room · procedure pending credentials

No `~/.config/hexapod/tapo.env` was present. No measured hardware result yet.

1. Lock pan, tilt and zoom. Disable tracking. Calibrate each actual sub-stream with a
   measured checkerboard at multiple distances and orientations. Record native resolution,
   OpenCV intrinsics and distortion, including any crop. Keep separate records for main
   and sub-streams. Survey a floor origin and two perpendicular room axes in the baseline
   with a tape. Check scale on a separate diagonal. Use +Y up, metres, camera −Z forward.
2. Keep the private sensor JSON, mesh, frames and survey outside the repo. For each
   camera supply `host`, `name`, stable `sensorId` in the scene and a `registration`
   object with `baseline` (absolute NPZ path), `resolution`, `intrinsics`, `distortion`,
   `candidates` (rough camera-to-scene poses in protocol order) and optionally
   `intervalSeconds` (default 60). The NPZ contains `triangles` (N × 3 × 3 scene metres),
   `uv` (N × 3 × 2 atlas pixels, top left origin) and `texture` (H × W × 3 uint8 RGB).
   Use a textured baseline before placing any markers. Keep credentials only in the
   private Tapo environment file. Start the relay with `scripts/dev-up.sh --sensors "$PRIVATE/sensors.json"`
   for a new local scene, omitting sensor IDs for newly created sensors. For an existing
   scene run `uv run python -m hub "$SCENE_URL" "$PRIVATE/cameras.json"` against the
   generated go2rtc loopback config. Confirm the sensors are real and the expected IDs
   have registered. Save the registered sensor's `calibration` object as `fix.json`.
3. From `tools/live`, run `uv run python -m register.markers print "$PRIVATE/targets.pdf"`.
   Print A4 at 100%, verify the 180 mm black outer edges with a ruler and keep the pages
   upright. Pages 1–6 carry ArUco DICT_4X4_50 IDs 0–5. Spread them over at least two walls
   and different heights and depths. Tape-measure each outer black corner independently
   from the surveyed axes, cross-checking distances from another point. Write
   `survey.json` keyed by decimal ID strings, each value four scene xyz triples in metres
   clockwise from top left. Use at least three visible noncoplanar markers per camera.
4. Save native greyscale or RGB sub-stream PNGs in a private directory without rescaling.
   Run `uv run python -m register.markers check "$PRIVATE/survey.json" "$PRIVATE/fix.json" "$PRIVATE"/frames/*.png`.
   This compares the pre-marker fix against an independent PnP solution using only surveyed
   corners. Inspect survey pixel RMS and repeat with another marker layout to quantify
   survey uncertainty. Remove targets and repeat with new fixes for 20 bursts per mount.
   Report p50/p95, misses and uncertainty for both cameras. Leave the result unverified
   if survey uncertainty spans the pass line. Finally move a mount by a measured 5 cm
   and verify a new drift revision with the previous calibration retained.

## T4 · Live Reality View

2026-12-19 · hwgeekom · Intel Core Ultra 9 285H · Linux · Chromium 1440 × 900 ·
SwiftShader · loopback LiveKit and Postgres. Five independent room runs,
one Playwright worker. Simulated fixed Tapos (two RGB views) and a parked
phone (RGB plus 80 × 60 axial depth). The hub processes 384 × 216 sensor frames
at a nominal 5 Hz before publishing the video preview. No network models.

| Measure                                     |   N |    p50 |    p95 | Pass line         |
| ------------------------------------------- | --: | -----: | -----: | ----------------- |
| First person frame to first observed draw   |   5 |  74 ms | 241 ms | < 1 s             |
| Observed person frame to draw               | 198 |  78 ms | 182 ms | < 1 s             |
| Drawn foot position vs scripted position    | 198 | 3.0 cm | 7.7 cm | ~15 cm            |
| Chair move to persisted rebuild and publish |   5 | 795 ms | 811 ms | 5/5 caught, moved |
| Predicted foot error, 100 ms held out       |  40 | 3.8 cm | 7.1 cm | Beats last seen   |
| Last-seen foot error, same frames           |  40 | 5.3 cm | 7.6 cm | Comparison        |

Stamp before simulating each frame. Match the first completed Three.js draw
submission for each displayed observed element version to the exact sensor
timestamp. The measurement includes processing, database commit, room delivery
and browser scheduling. It excludes display scanout. Samples superseded
before draw and predictions are excluded from the observed distribution.
The first appearance clock starts with the first frame containing the person.
Chair timing starts with the first frame showing the displaced chair. The
test checks the changed geometry and unchanged versions of all other tiles,
then replays the original belief and the current reconstruction. Browser
percentiles use nearest rank. The prediction comparison uses NumPy percentiles
on one deterministic replay with intermediate poses withheld from the filter.

A separate 2× screenshot run measured 114 ms to first appearance and
135 / 298 ms to draw over 34 observations, with 2.8 / 7.2 cm error and a
915 ms chair catch. Earlier 2× trials missed the targets (1,479 ms first
appearance under load and a 15.4 cm clipped entrance error). Processing now
precedes preview encoding, previews keep native resolution and clipped
silhouettes use foreground depth. The thresholds are unchanged.

[Live](images/live-reality/reality-live.jpg) · [Replay](images/live-reality/reality.jpg) ·
[Method and limits](DECISIONS/0021-t4-live-reality.md)

Reproduce from the repository root with the local room tools installed.

```sh
export E2E_PORT=5284 HEAVY_CPUS=4 TMPDIR="$HOME/.cache/live-reality-tools/tmp/t4"
mkdir -p "$TMPDIR"
heavy pnpm --filter @twin/web exec playwright test e2e/scene-reality.spec.ts --repeat-each=5 --workers=1
REALITY_SHOTS=1 heavy pnpm --filter @twin/web exec playwright test e2e/scene-reality.spec.ts
(cd tools/live && heavy uv run pytest -qs tests/test_reality.py)
```

## T5 · Agent model

2026-12-19 (Pacific) · hwgeekom · Intel Core Ultra 9 285H · Linux 7.0.0-38-generic · CPU · Simulated.
From `tools/live` run `HEAVY_CPUS=4 heavy uv run python -m experiments.agent --local`.
The fixed seeds cover exposure (±8%), Gaussian noise (σ 2/255) and JPEG quality 88 at 640 × 360.
Percentiles are p50 / p95. The spec sets a zero-regression gate for E3 and no numerical accuracy
thresholds for E1 or E2.

### E1 · Centres in scene metres

Two simulated Tapos and one phone, all with known calibration. Ten coloured boxes represent the
objects. The offline model receives RGB and named swatches. It segments connected regions and
triangulates their centroids from at least two views by least squares. The scorer alone receives
the reference coordinates. Found **10/10**. Euclidean centre error **0.72 / 3.84 cm**.
The largest error was **5.37 cm** on the clock. The model and triangulation took 226 ms in this run.

| Target | Estimated x, y, z (m)    | Error (cm) |
| ------ | ------------------------ | ---------: |
| Album  | −1.6590, 0.4987, −0.6441 |      0.619 |
| Case   | −0.8355, 0.4951, −0.6494 |      0.739 |
| Tin    | 0.0009, 0.4951, −0.6491  |      0.505 |
| Clock  | 0.7776, 0.4884, −0.6519  |      5.372 |
| Toy    | 1.6674, 0.4873, −0.6630  |      1.960 |
| Vase   | −1.6663, 1.4194, −1.4031 |      0.706 |
| Cup    | −0.8293, 1.4174, −1.4051 |      0.575 |
| Radio  | 0.0044, 1.4159, −1.4070  |      0.921 |
| Basket | 0.8330, 1.4155, −1.4003  |      0.545 |
| Stool  | 1.6670, 1.4143, −1.3988  |      0.911 |

**Claude and real-room E1 are unmeasured.** No Anthropic key was configured. With
`ANTHROPIC_API_KEY` set, omit `--local` to run the same simulated test using `claude-opus-5-5`.
This sends the fit images and catalogue to Anthropic. The response fixture tests parsing only.
The offline results depend on distinctive colours, visible targets and exact extrinsics.

#### Real-room protocol

1. Register both Tapos and the phone in the same metre frame. Mark origin and orthogonal X/Z
   baselines on the floor. Check calibration on independent marks and save poses, intrinsics,
   calibrated resolution, frame timestamps and synchronisation residuals.
2. Choose ten objects spanning sizes, repeated colours and partial occlusion. Define a centre on
   each bounding box. Plumb it to the floor, tape X and Z along the baselines and Y vertically.
   Have a second reader repeat the measurements. Record both readings and disagreement separately.
3. Keep the room static for a synchronized pair of Tapo frames and a short phone arc. With approval
   for external images, give the model only the frames and the object catalogue. Keep the tape
   sheet blind. Save detections, model ID, frame IDs and the triangulated centres before unblinding.
4. Score Euclidean error in cm against the mean of the two readings, report all ten rows, p50,
   p95, misses and swaps. Report calibration and tape uncertainty separately. Repeat after
   rearranging the room. Keep real, simulated and fallback results separate.

### E2 · Moved object

Ten single moves (Δx 0.46 m, Δz 0.28 m) and ten static controls, three views each. The expected
renderer gets the old oriented boxes. It ranks median normalized RGB errors inside their eroded
footprints, requiring two views and a residual above 0.15. Each trial uses a fresh simulated
capture. **10/10 hits, 0 wrong identities, 0/10 static false alarms**. Highest residual per trial
was 0.278 / 0.363 for moves and 0.066 / 0.079 for controls. Detection took **25.02 / 25.95 ms**
per three-view trial. These separated targets do not measure performance in clutter.

### E3 · Held-out photo check

Run the worker's build loop on the furnished room with unnamed mesh packets. Fit on the three
rig views and check on unseen phone poses at 1, 4 and 15 s. Each paired check scores
1 − mean absolute RGB error / 255 on the union of the two rendered silhouettes, using the
same surrounding ring to estimate exposed background. Average over visible views. Reject
missing evidence, a score below 0.6 or any decrease. No tolerance is applied to a decrease.

| Trial                     | Objects | Accepted | Rolled back | No view | Before        | Proposed      | Kept          | Regressions |
| ------------------------- | ------: | -------: | ----------: | ------: | ------------- | ------------- | ------------- | ----------: |
| Proxy → parts             |      29 |       27 |           1 |       1 | 0.762 / 0.810 | 0.894 / 0.977 | 0.894 / 0.977 |           0 |
| Corrupted texture control |      27 |        0 |          27 |       0 | 0.914 / 0.980 | 0.604 / 0.674 | 0.914 / 0.980 |           0 |

**Pass, zero regressions.** The invisible candidate contributes zero to all three distributions.
A rejected first proposal leaves no committed instance. A rejected update keeps the prior instance.
The negative control deliberately recolours all accepted parts magenta and recomputes the paired
baseline. Its comparison area differs from the proxy trial.

From in-memory input to proxy **231 / 232 ms**, to accepted write **307 / 433 ms**.
These timings exclude capture, network and database latency. The spec's 30 s–2 min proxy and
30 min–10 h refined-object targets remain unverified for real scans. The [model](images/live-reality/agent.jpg)
and [inspector](images/live-reality/agent-chair.jpg) show the separate loopback LiveKit run.
