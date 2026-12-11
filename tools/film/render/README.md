# Film render (Modal GPUs)

Renders `~/.cache/hex-film/blend/hillside.blend` with Blender 4.2.3 Cycles + OptiX, one Modal task per
frame, at most 8 GPUs at once, never deployed and never kept warm (`min_containers=0`,
`scaledown_window=2`).

```sh
uv run tools/film/render/cli.py smoke                      # 1 cube frame, about a cent
uv run tools/film/render/cli.py bench                      # 1 wide + 1 tall hillside frame, final settings
uv run tools/film/render/cli.py bench --scene proxy --gpu L40S   # GPU comparison on a stand-in scene
uv run tools/film/render/cli.py forecast                   # measured s/frame x frames x price
uv run tools/film/render/cli.py stills wide:120 tall:300   # look-test stills -> ~/.cache/hex-film/stills/
uv run tools/film/render/cli.py frames --dry-run           # the full film: plan + forecast, no launch
uv run tools/film/render/cli.py frames                     # the full film (needs Harrison's approval)
uv run tools/film/render/cli.py download [--masters]       # -> ~/.cache/hex-film/frames/<crop>/<chapter>/NNNN.png
uv run tools/film/render/cli.py spend                      # from `modal billing report`
```

| File             | What                                                                                            |
| ---------------- | ----------------------------------------------------------------------------------------------- |
| `settings.py`    | The render settings (Cycles, AgX, OIDN, motion blur, samples, crops): the only place they live  |
| `plan.py`        | Pure, unit-tested: frame planner, resume, forecast, budget gate, billed spend                   |
| `shutter.py`     | Pure, unit-tested: per-frame image motion from the cameras, smoothed into the shutter table     |
| `render_app.py`  | Modal app `hex-film-render`: image (official 4.2.3 tarball, sha256-checked), volume, `render()` |
| `blender_job.py` | Runs inside Blender: applies the settings, picks OptiX, writes 16-bit and 8-bit PNGs            |
| `smoke_scene.py` | Builds the cube (smoke) or the heavier proxy scene in an empty Blender                          |
| `cli.py`         | The commands above                                                                              |

## Rules

- **Budget gate on every launch.** Forecast (measured s/frame x frames x Modal's published per-hour price for
  the GPU + 4 CPU + 16 GiB) plus spend to date must stay under `--cap` (default $5). Unmeasured work (smoke,
  bench) is priced at its timeout, the most it can cost. Spend to date is `modal billing report` for apps named
  `hex-film-render*` since 2026-12-10, plus the launch forecast of any run billing has not caught up with
  (it lags by minutes; trusted 15 minutes after a run ends). `--allow-over` is for the coordinator after Harrison approves.
- **Resume.** A frame is done when its 8-bit PNG exists on the volume (the 16-bit master is written first).
  `frames` skips done frames before forecasting; `render()` checks again. A changed .blend does not invalidate
  old frames: delete them on the volume (`modal volume rm hex-film-render frames/<crop>/<chapter>`) first.
- **Timeouts** are at least twice the measured s/frame (minimum 600 s); 1800 s until measured.
- **frames runs detached**, so a dropped laptop link does not cancel it. Never stop a running render without
  asking.
- Holds render once; a hold with a `source` frame (the `map`) renders nothing.
- **Shutter.** 180 degrees, except in the overview, where `settings.shutter_rule` shortens it so the
  ground streaks at most 4 px at 1080p (never under 0.12 of a frame). `scene.py` stores the per-crop
  table as `scene["hex_film_shutter"]`; `blender_job.py` applies the rendered frame's value.

## GPU choice: L40S (measured 2026-12-10)

Prices are Modal's published rates (`modal billing rates`, 2026-12-10): L4 $0.74/h, A10G $0.99/h, L40S $1.99/h,
A100 40 GB $2.19/h, plus $0.0473/core/h and $0.008/GiB/h, so a container with 4 cores and 16 GiB costs L4 $1.057,
A10G $1.307, L40S $2.307, A100 $2.507 per hour. Task seconds include loading Blender and the scene.

| GPU        | hillside f187 render s (wide / tall) | task s (wide / tall) | $/frame (wide / tall) | proxy render s                          |
| ---------- | ------------------------------------ | -------------------- | --------------------- | --------------------------------------- |
| L4         | 66.3 / 55.9                          | 77.0 / 71.3          | 0.0226 / 0.0209       | 12.9                                    |
| A10G       | 43.8 / 38.4                          | 53.9 / 47.1          | 0.0196 / 0.0171       | 12.8                                    |
| **L40S**   | **21.7 / 19.8**                      | **27.8 / 25.4**      | **0.0178 / 0.0163**   | 6.7                                     |
| A100 40 GB | not run                              |                      |                       | 404.5 (OptiX on a GPU without RT cores) |

On the real scene (alpha-cut grass, deep transparent bounces) the L40S is both the cheapest per frame and
2.8x faster than the L4; the proxy scene had favoured the L4, so re-bench when the scene changes a lot.
The A100 has no RT cores and is 30x slower under OptiX: never use it here. (Modal also served an
80 GB A100 for one of the `A100-40GB` tasks.)

## Volume `hex-film-render`

`cache/{blend,assets}` (uploaded from `~/.cache/hex-film`; only changed files, tracked in
`~/.cache/hex-film/render/uploaded.json`), `frames/` and `frames16/<crop>/<chapter>/NNNN.png`, `stills/` and
`stills16/<crop>_<frame>.png`, `bench/`, `smoke/`. Inside the container the local cache path is a symlink to
`/vol/cache`, so the .blend's absolute and relative asset paths resolve unchanged.
