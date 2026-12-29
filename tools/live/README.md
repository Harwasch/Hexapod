# Live workers

## Browser geometry benchmark

Run from `tools/live`. Use a separate output directory and a test deployment with one
L4. GPU calls cost money. Replay only reads local replies. The input directory contains
`<ms>.jpg`, `truth.json` (timestamp to row-major OpenGL camera-to-world in metres),
`lens.json` (normalized `k`) and `<ms>.depth.png` (axial uint16 millimetres).

```bash
export F="$HOME/.cache/hexcam-tmp/office/frames" R="$HOME/.cache/cx-runs/a"
export TMPDIR="$R" HEAVY_CPUS=4 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export LIVE_VISION_APP=worldops-live-vision-test-a-cx3d
# Once per orientation against your own test app
heavy uv run --group vision python -m vision.bench "$F" --pause --diagnose \
  --save "$R/cache-land" --views "$R/land"
heavy uv run --group vision python -m vision.bench "$F" --pause --diagnose \
  --portrait --save "$R/cache-port" --views "$R/port"
# Free replays, also try without --gap
heavy uv run --group vision python -m vision.bench "$F" --pause --diagnose \
  --replay "$R/cache-land" --gap 8 16 --views "$R/land-gap"
heavy uv run --group vision python -m vision.bench "$F" --pause --diagnose \
  --portrait --replay "$R/cache-port" --gap 8 16 --views "$R/port-gap"
```

- `--pause` fixes window membership regardless of GPU latency. The live spacing is
  330 ms, five new frames per window and three shared. The gap drops replies for
  zero-based windows 8 through 15 (about 13 s), then delivers the original next
  window whose overlap was never placed. This reproduces loss of shared stamps
  without spending GPU again. `post_gap` counts output poses after the missing interval.
- Portrait rotates RGB, depth, poses and calibration clockwise. Gravity is world up
  expressed in the rotated camera. The browser starts with its ordinary 66° lens.
  The measured lens and poses are reserved for scoring, diagnosis and gravity.
- `ate_rmse_cm` uses a similarity fit of camera centres. `scale_error_pct` is the
  signed percentage by which the live track is too large. `tilt_deg` is the median
  angle between estimated and true up before alignment.
- `--views` runs the estimated envelopes through the live depth checks and photo
  selector, using recorded JPEGs in place of video. It scores the union of vertices
  used by the viewer's photo triangles, before optional splat refinement. Only
  translation and yaw are aligned from the camera pairs. Both clouds get one sample
  per 2 cm voxel. LiDAR is sampled once a second across the entire walk, including
  gaps. Reported distances are nearest LiDAR neighbours in cm. Coverage is the
  reverse percentage within 10 cm. The two JPEGs show these textured samples from
  fixed oblique and overhead directions with framing set by LiDAR.
- `first_3d_s` estimates the time from the first frame to an encodable photo patch,
  including wake (concurrent with collection), inference and placement. It excludes
  room transport, persistence and viewer latency. Replay reports no live latency.
  `dollars` estimates L4 inference requests only. Include startup, idle and CPU/RAM
  separately. Without `--views` or `--gap` the original scale and rotation sweep runs.

### Office baseline

The only distinct real capture available here is the 65 s office walk (979 frames).
These are the original worker's scores with the commands above. Full runs placed
195 poses in 39 windows and produced 53 accepted photos in either orientation.
After the gap the old worker published 113 poses in a new coordinate system.

| Input         | ATE cm | Scale error | Surface p50 / p90 cm | Covered |  Tilt |
| ------------- | -----: | ----------: | -------------------: | ------: | ----: |
| Landscape     |    7.9 |       +9.3% |         6.84 / 27.85 |  59.89% | 4.24° |
| Portrait      |   15.5 |      +25.5% |         7.48 / 20.57 |  66.88% | 5.83° |
| Landscape gap |   27.4 |      +40.4% |        20.97 / 61.45 |  30.94% | 1.79° |
| Portrait gap  |   36.9 |      +73.2% |        10.73 / 29.70 |  44.70% | 2.00° |

The original quality runs reached a patch in 36.91 s landscape (severe shared-host
I/O contention) and 2.43 s portrait (warm). Measure cold starts independently with
`uv run --group vision python -m vision.cold "$F" <test-app-id>`. It waits for zero
containers between trials, verifies distinct IDs and times a wake plus the first
five images through an encodable patch. The frames are ready when the test starts.

### GPU cold starts

For a test, choose an unused name starting with `worldops-live-vision-test-` in
`LIVE_VISION_APP`. With that variable exported, run
`uv run --group vision modal deploy ../../infra/modal/live_vision.py` from here.
The test deployment allows one L4. For an unsnapshotted control, remove both snapshot
options and use `@modal.enter()` in a test copy. Check the app ID before running
`vision.cold`. Separate snapshot creation from restore using the test app logs.

On the office walk's first five landscape frames, each trial woke a distinct container.
Times include the round trip from this host. These are cold-start probes with images
already available, independent of the paced replay and later CPU changes.

| Trial group        | Wake + first window (s) | First patch (s)     |
| ------------------ | ----------------------- | ------------------- |
| No snapshot        | 22.51, 22.41, 18.57     | 22.53, 22.44, 18.59 |
| Creating snapshot  | 30.04, 18.95            | 30.05, 18.97        |
| Restoring snapshot | 8.58, 10.85, 49.79      | 8.60, 10.87, 49.80  |

Median first patch fell from 22.44 to 10.87 s on restore. The slow restore exceeded
the browser worker's 20 s picture retention. Snapshot availability and scheduling
still matter for short scans. The test deployment is separate from the live service.

### Browser replay after the changes

| Input         | ATE cm | Scale error | Surface p50 / p90 cm | Covered |  Tilt |
| ------------- | -----: | ----------: | -------------------: | ------: | ----: |
| Landscape     |    7.9 |       +8.5% |         6.11 / 27.06 |  64.08% | 0.29° |
| Portrait      |   15.3 |      +26.0% |         6.56 / 19.02 |  74.30% | 0.27° |
| Landscape gap |    8.8 |      +11.3% |         6.53 / 27.34 |  56.69% | 0.36° |
| Portrait gap  |   12.8 |      +27.4% |         7.73 / 25.79 |  57.34% | 0.31° |

After a gap, the worker now waits for visual matches to stored 3D points, checks
their pose, gravity and relative depth, then resumes in the original world.
Checking absolute depth alone placed 73 and 58 post-gap cameras. Fitting a common
scale to check their shape recovered 103 and 113, respectively. While waiting,
the page hears `lost` with an unchanged count. The geometry packets remain v1.
The level correction assumes the sender has normalized the accelerometer sign.

Dense 100 × 56 packets gave mixed coverage. Five shared frames raised full-walk
ATE to 21.2 and 23.5 cm. Both experiments were dropped. The worker still sends
80 × 60 (transposed for portrait), using up to six prior depth maps to average
agreeing rays and reject unsupported foreground before transmission. Portrait
scale is still weak. These are estimated surfaces on one real scene.
