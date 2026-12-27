# Live Reality · integrated measurements

## Run 9 · Lasting places · 2026-12-20

HWGeekom, Intel Core Ultra 9 285H, Linux 7.0.0-38-generic. All evidence
was simulated. The API, PostGIS and room server ran locally. The renderer
supplied ground truth only to the scorer. The matcher received coarse
candidate locations, JPEGs, noisy depth and reported local poses.

### Held-out revisits

One seven-view sweep established the baseline. Eight visits started at
different positions across 4.46 m, each with a new local origin and random
yaw. Each three-view burst moved 42 cm horizontally and changed height,
pitch and direction. The simulation used correlated tracking drift,
lighting changes, exposure variation, pixel noise, JPEG compression,
80 × 60 LiDAR with range-dependent noise, mixed depth edges and missing
returns. The baseline drift model includes a partial map correction after
4 m. No model or image service was involved.

| Loopback admission test                                               |           Result |         Pass line |
| --------------------------------------------------------------------- | ---------------: | ----------------: |
| Revisit joined the original place                                     |              8/8 | ≥5 starting poses |
| Same GPS cell, identical geometry and furnishings, different textures | 0/8 false merges |                 0 |
| Same GPS cell, different room geometry and textures                   | 0/8 false merges |                 0 |
| Same visual room far outside the GPS radius                           | 0/8 false merges |                 0 |
| Translation error p50 / p95                                           | 0.437 / 0.639 cm |   ≤2 cm per visit |
| Rotation error p50 / p95                                              |   0.029 / 0.052° |   ≤0.5° per visit |

The place ended with nine scans. Every negative received a distinct new
place without a prompt. The worst translation was 0.667 cm and the worst
angle was 0.053°. These errors measure the recovered scan-to-place transform
at the local origin. They do not bound subsequent AR tracking drift. The
false-match rate of 0/24 applies to this test set only.

Time from the initial request to the final grant was **3.290 / 3.370 s**
(p50 / p95). The initial request took 527 / 629 ms and overlapped the
2.6 s capture window. The match request took 681 / 759 ms. The test
released pre-rendered positive bursts at the phone cadence, measured
wall time over HTTP and included database writes. The negative trials
skipped the capture wait. The first seven and up to five recent keyframes
formed a growing reference set. The timings exclude camera encoding,
Internet latency, a human choice and connecting WebRTC.

A separate migration rehearsal populated 100 synthetic legacy scenes with
phone and fixed sensors, calibrations, events, jobs and archives. All 100
recordings retained their identifiers and links. Downgrade reproduced all
rows in the seven populated tables and re-upgrade succeeded. The separate
committed migration test also exercises a null legacy scan ID and a second
recording added after upgrade. See [rollback limits](DECISIONS/0024-lasting-places.md).

A separate fixed-baseline test used the original seven references on
every trial. It matched 8/8 and rejected 8/8 lookalikes with translation
0.662 / 0.905 cm, rotation 0.053 / 0.093° and compute time 404 / 409 ms
including feature extraction. NumPy percentiles throughout.

### Decision thresholds

Seven separate calibration starts (seeds 791–797) used the same room
generator, with one true and one same-layout negative walk at each start.
Held-out starts and noise seeds (107–114) were separate. The measured
separation defines an initial operating point for this simulator.

| Statistic                        |  True revisits | Same-layout negatives | Automatic gate |
| -------------------------------- | -------------: | --------------------: | -------------: |
| Inlier pairs                     |       852–1060 |                 23–51 |           ≥210 |
| Inlier fraction                  |    0.704–0.748 |           0.123–0.219 |          ≥0.46 |
| RMS residual                     | 15.37–16.12 mm |        18.89–21.96 mm |       ≤17.5 mm |
| Second principal axis RMS spread |  1.025–1.300 m |         0.656–1.102 m |         ≥0.5 m |

The support cutoff rounds the geometric mean of the closest counts.
Fraction and RMS use rounded midpoints of the measured gaps. Spread is
a degeneracy check at about half the smallest positive extent. It cannot
distinguish rooms on its own. Counts include frame-pair matches, so they
need recalibration for another camera or reference sampling strategy.

Following the fixed-camera solver, use SIFT with contrast 0.018, a 0.75
descriptor ratio, a 5% depth-edge limit and at least 12 supported pairs.
Lift the correspondences on both sides, estimate a rigid transform from
three-pair hypotheses (up to 256), and tighten from 60 to 40 to 30 mm.
The final radius is about twice the calibration RMS. Run three closest-point
iterations on feature-supported surfaces. First-frame alignment supplies
another hypothesis. A viable candidate needs spatial spread and either
the count or fraction gate. Exactly one automatic fit selects the place.
Otherwise a viable candidate requires a thumbnail tap or **New**. With no
viable candidate, keep the new place. GPS only shortlists within 150 m.

From `tools/live`, run `heavy uv run python -m sim.places --calibrate`,
then `heavy uv run python -m sim.places`. For the HTTP run, start an isolated
`scripts/dev-up.sh --synthetic --no-workers` stack and pass its loopback
API base to `heavy uv run python -m sim.places_api "$api"`. Stop the stack
with `scripts/dev-down.sh`. The benchmark deletes its temporary places.
See the [place index](images/live-reality/places-index.jpg) and
[two-scan timeline](images/live-reality/place-timeline.jpg).

A real device still needs to establish depth and JPEG orientation,
timing, tracking stability, sparse-texture behavior, GPS availability
indoors, mobile latency and the usability of the choice during recording.
The [phone preflight](../apps/ios/SDK_PREFLIGHT.md) covers those checks.

## Run 6 · 2026-12-19

HWGeekom, Intel Core Ultra 9 285H, Linux 7.0.0-38-generic, HEAVY_CPUS=8,
one Playwright worker, Chromium at 1440 × 900 with SwiftShader. All new
measurements use simulation on loopback. Old columns refer to the original
track runs preserved below. Each pair is p50 / p95. The browser uses nearest
rank for p95. T1 also uses nearest rank for p50. Other browser medians average
the two middle samples. Numerical experiments use NumPy percentiles.

### T1 · transport and rendering

Both publishers are pinned simultaneously. Each window follows 2.5 s of
settling and spans ten seconds. The timer starts before packing and ends on
return from the first WebGL draw submission that consumes the update.
Several messages can land in a single draw. This measures neither display
scanout nor the delivery of every requested frame.

| Preset and topic |    Old ms | Run 6 ms |   N | Send to receive ms | Receive to draw ms |
| ---------------- | --------: | -------: | --: | -----------------: | -----------------: |
| Idle pose        |   10 / 27 |  13 / 31 | 199 |              1 / 3 |            13 / 29 |
| Watch pose       |   15 / 17 |  26 / 30 | 598 |              1 / 3 |            25 / 29 |
| Live pose        | 103 / 295 |  25 / 92 | 557 |             2 / 16 |            21 / 91 |
| Live mesh        | 107 / 314 | 22 / 102 | 109 |             3 / 15 |            20 / 91 |
| Scan pose        |  91 / 222 | 32 / 221 | 471 |             3 / 51 |           26 / 219 |
| Scan mesh        |  88 / 230 | 32 / 213 |  95 |             5 / 72 |           24 / 211 |

**Pass at p95 under 500 ms.** Scan pose p95 exceeds the 100 ms responsiveness
target. Under load the publishers also fell short of the requested total of
600 pose packets for two 30 Hz streams. No device or physical LAN result is implied.

| Preset | Source | Old mean Mbit/s | Video |  Data | Run 6 mean | One-second totals |
| ------ | ------ | --------------: | ----: | ----: | ---------: | ----------------: |
| Idle   | Phone  |           0.076 | 0.077 | 0.004 |      0.081 |     0.081 / 0.097 |
| Idle   | Tapo   |           0.006 | 0.076 | 0.004 |      0.080 |     0.075 / 0.112 |
| Watch  | Phone  |           1.013 | 0.930 | 0.091 |      1.021 |     1.006 / 1.101 |
| Watch  | Tapo   |           0.084 | 0.931 | 0.012 |      0.943 |     0.982 / 1.068 |
| Live   | Phone  |           3.154 | 3.673 | 1.515 |      5.188 |     5.019 / 6.070 |
| Live   | Tapo   |           0.373 | 3.467 | 0.014 |      3.481 |     3.480 / 4.648 |
| Scan   | Phone  |           3.661 | 2.883 | 1.456 |      4.340 |     4.178 / 5.847 |
| Scan   | Tapo   |           0.381 | 2.651 | 0.013 |      2.664 |     2.648 / 3.852 |

Received video uses WebRTC inbound RTP counters. Data counts application payloads.
Rates exclude transport overhead and the independent raw upload. New Tapo imagery
has much more texture. Old rates have no one-second distribution. Phone Watch and
Live means exceed the approximate 1 and 5 Mbit/s budgets by 2.1% and 3.8%.
Depth has a bitrate reservation. Variable mesh and control traffic can overshoot it.

With the new simulator before optimisation, Live and Scan poses took 119 / 482
and 263 / 1,007 ms. Scan transport alone took 6 / 60 ms and the browser portion
221 / 921 ms. Hiding geometry left Live at 104 / 319 ms. With video playback
also paused, Scan still took 99 / 512 ms. The shared CPU was throttling while
the synthetic camera transcoded a static image in parallel with WebRTC, software
rendering and scan fusion. Pre-encoding the RTSP loops brought Live to 13 / 56
and Scan to 119 / 389 ms in one diagnostic run. The fusion worker now subscribes
only to scanning RGB-D sources with intrinsics. Sharing exact mesh vertices then
cuts duplicate payload without changing geometry. A run before vertex sharing
measured 44 / 302 and 30 / 157 ms. The tails vary with scheduling. This evidence
localises most delay to host and draw contention. It cannot isolate a hardware
decoder cost. Reproduce with `tools/live/bench/run.sh`. The diagnostic toggle
is `SCENE_PROFILE=1`.

### T2 through T4 · pass lines

| Measure                                    |          Original |             Run 6 | Line and result        |
| ------------------------------------------ | ----------------: | ----------------: | ---------------------- |
| First projected photo, ms                  |     596.5 / 1,062 |         278 / 355 | <2,000, 5/5            |
| First active splats, ms                    |     5,103 / 6,373 |     2,768 / 2,841 | <30,000, 5/5           |
| Tapo East, cm                              |   0.0487 / 0.1358 |   0.1460 / 0.3147 | <2, 20/20              |
| Tapo East, °                               | 0.00883 / 0.01530 | 0.02271 / 0.03370 | <0.5, 20/20            |
| Tapo West, cm                              |   0.0331 / 0.0524 |   0.9880 / 1.3317 | <2, 20/20              |
| Tapo West, °                               | 0.00320 / 0.00737 | 0.10958 / 0.14621 | <0.5, 20/20            |
| Tapo pooled, cm                            |   0.0399 / 0.1335 |   0.4166 / 1.3158 | <2, 40/40              |
| Tapo pooled, °                             | 0.00564 / 0.01530 | 0.04333 / 0.13689 | <0.5, 40/40            |
| Person first appearance, ms                |          74 / 241 |           83 / 90 | <1,000, 5/5            |
| Observed person to draw, ms                |          78 / 182 |        59.5 / 114 | <1,000, 200 draws      |
| Foot error, cm                             |         3.0 / 7.7 |       3.14 / 9.27 | ~15, maximum 13.11     |
| Chair observation to committed rebuild, ms |         795 / 811 |         740 / 754 | 5/5 caught and rebuilt |
| 100 ms prediction, cm                      |         3.8 / 7.1 |       3.67 / 7.21 | Beats hold, 40 frames  |
| Hold last position, cm                     |         5.3 / 7.6 |       4.91 / 7.61 | Control                |

**T2.** The clock starts before rendering the phone's first frame. The CPU worker
uses the live room. It filters unsupported depth edges before projecting patches or
fitting splats. The median initial draw contained 13,474 splats and grew to 25,868.
Machine load and the synthetic camera loop changed. A faster time alone does not
establish a quality improvement. GPU refinement remains unmeasured.

**T3.** Five phone views at 960 × 540 supply JPEG textures, uncertain 80 × 60
depth and drifting poses to T2's triangle grid. Registration gets that reconstruction
and approximate candidates, with starts perturbed up to ±16 cm per axis and ±5°.
Lighting, auto exposure, sensor noise and 512 kbit/s H.264 affect the fixed bursts.
The original solver lost all six initial attempts on the partial mesh. Normalising
only over valid overlap and excluding optical flow windows at holes restored tracking.
The worst final errors were 1.49 cm and 0.173°. Repeated bursts share the same
reconstruction, intrinsics and surveyed simulation truth. Generalisation to other
scans and physical Tapos is open.

**T4.** Five browser replays use two estimated fixed cameras and the parked phone.
The production of static box priors remains simulated. The observation scene
omits the table and tabletop books. Chair timing spans the first changed frame to
persistence and publication of the rigid compound. The integrated product test
separately checks changed SPZ versions and a rewind.
The chair timing excludes completion of that additional preview work. The held-out
test uses the deterministic camera fixture at 5 Hz, with 100 ms prediction between
observations. The real-time replay and prediction test use different sample sets.

The local Tapo and Anthropic environment files were absent. No measured living-room
survey or Claude Opus 5.5 comparison is included. Sensor realism, actual thermal
limits, sustained 30 Hz, foreground and background handoff, physical LAN latency,
Apple SDK compilation and paid training remain unverified.

The [integration decision](DECISIONS/0022-live-integration.md) documents the
scripted demo, inputs and replay limits. Reproduce the browser trials below with
five repeats per spec and HEAVY_CPUS=8. Use the T3 command below for registration.

---

## Original track reports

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

### Camera release settings

The installed WorldOps Bridge uses **Device → Camera → Pair Tapo** in the place.
Copy the code and choose **Paste code** in the installed app within three minutes.
It sends a bearer code to `POST /api/v1/tapo/exchange` and receives the place's
publish-only credential. **Revoke Tapo** invalidates it. Device-request approval
is available to compatible clients. Only approve a request started on your PC,
check the request age and computer name, and compare the word with the app itself.
A different network requires a second confirmation.

The API setting `BROWSER_CAMERA` defaults to `off`. **Device** checks the place’s
browser camera offer. With the setting off the browser option is hidden and
a browser join returns 404. The `owner` mode limits testing to the founder’s
places. The `on` mode enables customer access. Tapo works independently.
The installed PC sends only its code or its device token. The signed-in place
owner pairs or revokes it and can correct calibration. The live service key
can register a camera automatically and cannot approve a bridge.

Migration `0063_bridge_requests` follows `0062_reports`. Both directions
retain the old phone and bridge codes. Downgrade cancels device requests.

### Moving browser sessions · CPU registration

Use one `register.moving.Session` per sensor and tracking origin, after v1.10 has
authenticated and paired the sensor's video and estimated geometry. Supply measured
phone keyframes in the place frame or the API's precomputed `relocalize.View` objects.
The phone matcher itself requires depth on both sides and fixes scale at one.

```python
from register.moving import Session

session = Session(place_frames)
for batch in paired_browser_keyframes:
    result = session.update(batch)
    if result.transform is None:
        print(result.state, result.reason)
        continue
    place_pose = result.transform.apply(batch[-1].pose)
    print(result.confidence, place_pose)
```

Pass ordered `buildup.geometry.Frame` objects or `register.moving.Keyframe(sensor, ms,
pose, rgb, k)` with session xyz and xyzw, sensor-clock milliseconds and optional
normalized intrinsics. Use `buildup.places.unpack(row, preview)` for saved T2KF
frames with `deviceMs`. Pass only one session from one sensor. Reset on a tracking
restart. The caller handles transport and retains inferred provenance. Estimated
depth is ignored during localization. Apply the scale to distances, never to quaternions.

The transform maps a session centre x to `translation + scale * Ry(yaw_deg) * x`,
with translation in metres, yaw about +Y and scale in place metres per session metre.
Recheck each batch. Only the last 12 localizations contribute. At least three views,
40 cm of separation and 60% support within 6 cm and 2° are required. The latest
view must support the fit, even when earlier views agree. Confidence reflects coverage, feature
quality and geometric agreement. It is a heuristic. Discard the old transform on
**not sure**. Run `heavy uv run pytest -qs tests/test_moving.py` from `tools/live`
for ±10% scale, wrong-room, tracking reset, replay and outlier checks. First-fit
timings include place feature preparation and PnP with input frames already available.

These simulation errors assume accurate session poses apart from a uniform scale
error. Live browser tracking has shown 32–36 cm session-pose errors. A single
similarity transform cannot correct non-rigid drift. A test injects 35 cm of
drift, both gradually and after a stable fit. Both cases return **Not sure**.
A consistent bias that resembles a change of origin or scale cannot be
identified from these observations alone.

### Fixed cameras · held-out lens and lighting stress test

From `tools/live`, run `heavy uv run python -m sim.holdout` on CPU. The original
`sim.mounts` cases and separate development rooms were used for tuning.
The evaluation seeds, layouts, lenses and scoring in `sim.holdout` were fixed
before tuning. The previous solver was measured on the same captures. Each of the six
reserved rooms varies the layout of the same synthetic furniture, surface textures,
depth noise and mounts. Each condition has two rooms with seven lens models
(205–925 px focal length at 640 × 360), two mounts per lens per room. The phone
sweep has five daylight RGB-D keyframes. The low-texture rooms have bare floors,
walls and rugs.

IR simulates a different spectral response, lamp falloff, compression and noise.
The IR-cut switch changes focal length by ±1–3%, centre by up to one pixel per
axis, and both radial coefficients. These are simulated perturbations. The two
IR rows use identical captures. The paired run estimates a daytime calibration
on that mount from its own noisy frames. It receives no ground truth. If that
solve fails it uses the independent night result. Count each night camera once
in each total. All uncertain solves count as misses.

| Condition             | Previous ≤2 cm / 0.5° | New ≤2 cm / 0.5° | New ≤10 cm / 2° | Not sure |
| --------------------- | --------------------: | ---------------: | --------------: | -------: |
| Day                   |                 24/28 |            28/28 |           28/28 |        0 |
| Low texture           |                 22/28 |            27/28 |           28/28 |        0 |
| IR                    |                 19/28 |            26/28 |           26/28 |        2 |
| IR with daytime prior |                 19/28 |            26/28 |           26/28 |        2 |
| Total using IR alone  |                 65/84 |            81/84 |           82/84 |        2 |
| Total using paired IR |                 65/84 |            81/84 |           82/84 |        2 |

The independent solves account for all 16 additional strict passes. Using a
daytime prior changed no pass/fail outcomes. The two IR failures happen before
confirmation. The previous and new solvers both pass 82 of 84 at the looser
threshold. These are simulation results. Real rooms, scan quality and IR optics
still need marker verification.

- Low texture, room 72883, 205 px, side −1 produced a registered pose with
  3.00 cm / 0.39° error.
- IR, room 93607, 205 px, side −1 returned **Not sure** for uncertain geometry.
  The paired daytime estimate itself missed at 4.23 cm / 0.27°.
- IR, room 93607, 520 px, side −1 had too few scan matches in both the
  daytime and night captures and returned **Not sure**.

The worker detects near-monochrome video as a possible filter switch and starts
a new 30-frame window. It matches SIFT landmarks on greyscale images, solves
pose and lens, then warps small scan patches onto the camera pixel grid. Local
normalized correlation tolerates exposure changes. The joint adjustment allows
small errors shared by all matches in a phone keyframe and downweights the
component of each reprojection error most sensitive to LiDAR depth. It rejects
poor coverage, ill-conditioned positions and unstable fits. Detected ArUco
markers stay out of both matching stages.

A full colour calibration on the same sensor can refine an independent night
solve. The worker compares both poses, combines consistent estimates and refits
the night lens against the current pixels. Disagreement produces **Not sure**.
An independently detected pan, reported lens change or switch to moving mode
invalidates the mount. The worker caches the daytime reference in memory. After
a restart it can recover the pose if the current saved calibration is a full
colour solve. Otherwise a new night solve runs without that prior.

### Fixed cameras · marker verification

Real cameras remain unverified. Use a new place for a test cohort so old visits and
retired hardware cannot mix layouts. Pair the installed bridge with the code
as described above. Leave it running. A parked browser, if enabled, must report
itself fixed.

1. Print the six A4 pages in `dist/WorldOps-ArUco-A4.pdf`. To regenerate from
   `tools/live`, run `uv run python -m register.markers print ../../dist/WorldOps-ArUco-A4.pdf`.
   Mount one of each ID flat, with white margins, on different walls and at different
   depths and heights. Keep at least three widely separated, noncoplanar squares
   visible in each camera. Lock pan, tilt and zoom. Leave the prints in place.
2. Make a daytime LiDAR phone scan. Pause close to each print from two or more angles
   so the full square and surrounding textured room are clear. Stop the scan. Automatic
   placement masks detected targets. If it says **Not sure**, use **Adjust camera**,
   drag the arrows, use **Rotate** and drag the rings, then **Save pose**.
3. From `tools/live` with the operator's `API_WRITE_TOKEN` already in the environment,
   run `uv run python -m register.verify PLACE_UUID` with the ID after `scene.html#`.
   It reads the published phone RGB/depth keyframes and joins as a viewer to sample
   each stream. No tape measurements or exported images are needed. Repeat under IR
   after the switch settles. Use `--phone SENSOR_UUID` to limit the reference to one visit.
4. Check the per-camera centimetres, degrees, reprojection RMS (analysis pixels) and
   pass flag. Missing video, inconsistent mapping and weak marker geometry count as
   failures. Rescan if IDs are missing. Only automatic placements within both 2 cm
   and 0.5° contribute to `nineInTen`. The command exits nonzero unless at least ten
   real cameras were evaluated and at least 90% met both limits. Compare the same
   camera IDs across day and night. A manual fix cannot establish automatic accuracy.

Marker-only PnP uses the camera's stored lens and the scan's metric coordinate system.
The check is independent of the placement correspondences but shares possible lens
and depth bias. Repeat with a fresh scan and layout near the acceptance boundary.

### Legacy mesh baseline and surveyed corner check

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
