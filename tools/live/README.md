# Live workers

## Draw this view

[WorldVerse package, model review, cost estimates and test commands](../../docs/WORLDVERSE.md)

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
heavy uv run --group vision python -m vision.bench "$F" --pause --diagnose \
  --upright-portrait --save "$R/cache-upright" --views "$R/upright-gpu"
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
- `--upright-portrait` keeps the original poses and gravity. It takes the centred
  9:16 crop of each frame, RGB columns [328, 632) and LiDAR columns [87, 169)
  on the office scan. Both boundary LiDAR pixel centres are inside the RGB crop.
  At each resolution the crop shifts the principal point and preserves focal
  lengths in pixels. LiDAR samples stay on their original rays without interpolation.
  The narrower field of view changes which surfaces count towards coverage.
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

### Office photo baseline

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

### Release surface replay

The vision worker publishes the existing 80 × 60 or 60 × 80 grid. It removes
depth discontinuities and rejects foreground contradicted by at least two of
the last six maps with no supporting view. The saved DA3 results have no
confidence plane. Every retained value comes from the current frame.
Only the release buildup worker integrates surfaces.

Run the same benchmark driver with the original and current workers from
`tools/live`, using the environment variables above. This uses the three saved
reply directories, a local C++17 compiler and the named Git revisions.

```bash
release="$R/shape-5938d7f12"
mkdir -p "$release"
for f in fusion.py fusion.cpp; do
  git show "5938d7f12:tools/live/buildup/$f" > "$release/$f"
done
for ori in land port upright; do
  baseline=36eed8ace
  flags=()
  if [ "$ori" = port ]; then flags+=(--portrait); fi
  if [ "$ori" = upright ]; then
    baseline=4adcdf39c
    flags+=(--upright-portrait --diagnose)
  fi
  before="$R/before-$baseline"
  mkdir -p "$before/vision"
  for f in worker.py track.py __init__.py; do
    git show "$baseline:tools/live/vision/$f" > "$before/vision/$f"
  done
  cp vision/{bench,surface,tsdf}.py "$before/vision/"
  for rev in base final; do
    modules="$PWD"
    if [ "$rev" = base ]; then modules="$before:$PWD"; fi
    for mode in full gap; do
      opts=("${flags[@]}")
      if [ "$mode" = gap ]; then opts+=(--gap 8 16); fi
      for surface in photo tsdf; do
        if [ "$surface" = tsdf ]; then opts+=(--tsdf "$release/fusion.py"); fi
        dest="$R/$surface-$rev-$ori-$mode"
        PYTHONPATH="$modules" heavy uv run --group vision python -P -m vision.bench "$F" \
          --pause --replay "$R/cache-$ori" --views "$dest" --track "$dest.json" \
          "${opts[@]}" > "$dest.out"
      done
    done
  done
done
```

`--tsdf` sends every exact timestamp pair from the estimated envelopes to a
fresh 3 cm volume at weight 0.3, before any photo selection. The TSDF ignores
depth beyond 4 m. The bench drains the final mesh, scores only vertices used by
triangles against the same full LiDAR reference, and colors them by height in
the two views. It does not simulate network or queue drops.

**Portrait compatibility.** The Python wrapper at `5938d7f12` requires at
least 64 columns and rejects every 60 × 80 grid. On that specific rejection,
the bench rotates depth, pose and intrinsics together by 90° without resampling.
`rotated_grids` counts these conversions. The portrait numbers below require
that adapter. The release receiver needs to accept 60 columns for live portrait.

| Office, before → after |      ATE cm |    Scale error | TSDF median cm |   TSDF p90 cm | LiDAR within 10 cm |
| ---------------------- | ----------: | -------------: | -------------: | ------------: | -----------------: |
| Landscape              |   7.9 → 7.9 |   +9.3 → +8.5% |    6.68 → 5.71 | 32.05 → 34.45 |     24.10 → 26.73% |
| Portrait               | 15.5 → 15.3 | +25.5 → +26.0% |    4.29 → 5.34 | 15.36 → 15.01 |     31.46 → 32.94% |
| Landscape gap          |  27.4 → 8.8 | +40.4 → +11.3% |   25.63 → 6.60 | 64.06 → 32.67 |      7.49 → 24.35% |
| Portrait gap           | 36.9 → 12.8 | +73.2 → +27.4% |   11.74 → 5.99 | 28.03 → 18.71 |     18.02 → 27.17% |

After a gap, the worker waits for visual matches to stored 3D points, checks
their pose, gravity and relative depth, then resumes in the original world.
The page hears `lost` with an unchanged count while waiting and `good` on
resumption. The worker placed 103 landscape and 113 portrait poses after the
gap. Full-walk median tilt fell from 4.24° to 0.29° and 5.83° to 0.27°.
Portrait scale and incomplete coverage remain weak. The only scene is the office.

### Upright portrait measurement

This comparison uses the `4adcdf39c` worker and track as the baseline. It
replays the same 39 cropped windows for both workers. TSDF scores use the
same `5938d7f12` portrait adapter described above. Both surface paths use
identical trajectories and the entire walk's cropped LiDAR reference.

| Before → after | Position RMSE cm |      Scale error |   Median tilt | TSDF median cm |   TSDF p90 cm |        Covered |
| -------------- | ---------------: | ---------------: | ------------: | -------------: | ------------: | -------------: |
| Full           |      24.5 → 24.8 |   +44.8 → +46.7% | 3.94° → 0.39° |  14.14 → 13.57 | 59.64 → 55.53 | 15.67 → 15.74% |
| Gap            |       39.2 → 8.6 | +134.4 → +126.0% | 8.38° → 0.96° |  34.24 → 51.27 | 59.93 → 67.46 |   3.05 → 0.84% |

**No relock after the gap.** The updated worker placed only the first 40 poses
(1.55 m) and held all later windows. The baseline placed 153 poses including
113 after the gap in a new coordinate system. The smaller gap RMSE describes
a much shorter track. Both full runs placed 195 poses. Full-walk scale is still
far off at +46.7%. The upright crop also narrows the field of view, so this
comparison cannot isolate a rotation effect or predict LR5's scale.

| Before → after | Photo median cm |  Photo p90 cm |        Covered |
| -------------- | --------------: | ------------: | -------------: |
| Full           |   15.54 → 14.65 | 52.21 → 49.49 | 47.67 → 49.18% |
| Gap            |   24.24 → 22.72 | 53.27 → 58.19 |  26.35 → 9.81% |
