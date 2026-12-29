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
