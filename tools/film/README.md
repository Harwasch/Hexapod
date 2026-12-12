# Hillside film

The restoration hero as a pre-rendered film (Harrison, 2026-12-10): Blender Cycles frames, scrubbed by scroll.
The real-time engine (`apps/web/src/lab`) stays in the repo but this page plays the film.

## Layout

| Path                           | Owner    | What                                                                                       |
| ------------------------------ | -------- | ------------------------------------------------------------------------------------------ |
| `tools/film/site/`             | terrain  | The real place: fetches USGS lidar and NAIP windows, derives heights, colour, oaks, shrubs |
| `tools/film/timeline/`         | timeline | Node exporter: runs the engine's plan and rig code, writes `out/*.json`                    |
| `tools/film/blender/world/`    | world    | bpy scripts: terrain, grass, oaks, broom, flagging, sky, sun, materials                    |
| `tools/film/blender/robot/`    | robot    | bpy scripts: hexapod + FA-2 arm model, IK rig, tripod gait, pull                           |
| `tools/film/blender/scene.py`  | world    | assembles world + robot + cameras from the timeline into one .blend                        |
| `tools/film/blender/urban/`    | urban    | a stand-alone still: the robot picking up litter on a city greenway edge (`urban.blend`)   |
| `tools/film/blender/hub/`      | hub      | the field operating base (20 ft container): `build_hub`, spec, DESIGN.md, look-dev stills  |
| `tools/film/blender/basecamp/` | hub      | a stand-alone still: the Hub deployed by the ranch road at golden hour (`basecamp.blend`)  |
| `tools/film/render/`           | render   | Modal app: Blender + OptiX GPU, resumable per-frame render, cost report                    |
| `tools/film/assets.toml`       | world    | every external asset: URL, sha256, licence (CC0 only); fetched to the cache                |
| `tools/film/CREDITS.md`        | world    | human-readable asset credits                                                               |
| `tools/film/encode/`           | player   | frames → AVIF/WebP chapter packs, manifest, overlay data, placeholder frames               |
| `apps/web/src/lab/film/`       | player   | scroll follower, chapter media loader, overlay sync                                        |
| `apps/web/public/film/`        | player   | encoded chapter media (the only binaries in git)                                           |

Caches and renders never go in git: `~/.cache/hex-film/{assets,blend,frames}`. The real place's data and its
derived textures live in `~/.cache/hex-film/assets/site/oak-bench/{raw,derived}`.

## Contract (all agents)

- Units metres. Engine world is three.js Y-up; Blender is Z-up: `blender = (x, -z, y)` of the engine's `(x, y, z)`.
  The timeline JSON is written in **Blender** coordinates.
- `fps = 24`. Frame `f` of chapter `c` is global frame `chapters[c].start + f`. Holds may be single frames repeated by the
  player (`"hold": true`), so they are rendered once.
- Crops: `wide` 1920×1080 (16:9) and `tall` 1080×1920 (9:16). Each crop has its own camera per frame.
- Chapters, in order: `opening` (hold), `descent`, `chase` (pulls), `overview` (pull back; the lawnmower pattern and
  pins draw as an HTML/canvas overlay), `map` (hold), `end` (short tail into the prices).
- `timeline/out/timeline.json`: chapters, per-frame cameras (both crops: position, look-at, vertical fov, lens),
  robot root pose per frame, foot plant targets, arm targets and pull events (plant id, start/grip/lift frames),
  pulled count and acres per frame, sun direction.
- `timeline/out/world.json`: terrain heightfield (grid, spacing, origin), oak instances (pos, scale, yaw, species),
  broom targets (id, pos, scale), swath rectangle, row lines.
- Overlay data (pins, rows, counters) is projected by the player with the same per-frame camera, so it stays sharp.
- `timeline/out/camera-overrides.json` (written by scene.py): the frames whose vertical fov the build widens to a
  28 mm drone lens (opening and top of the descent). The player must project its overlay with these fovs.
- Render settings live in one place: `tools/film/render/settings.py` (Cycles, AgX, OIDN, motion blur, samples).
- Budget: Modal spend for this film is capped at **$40** total; any forecast above that stops for Harrison's OK.
  Report spend from `modal billing report`, never estimates.

## Urban still

`tools/film/blender/urban/scene_urban.py` builds `~/.cache/hex-film/blend/urban.blend`: one frame, cameras
`cam_urban_wide` and `cam_urban_tall`, rendered with the film's settings through the still crops `urban_wide` and
`urban_tall` (`render/settings.py` `STILL_CROPS`, kept out of the film's `CROPS`):

    blender -b --python tools/film/blender/urban/scene_urban.py -- --out ~/.cache/hex-film/blend/urban.blend
    uv run tools/film/render/cli.py stills --scene urban urban_wide:1 urban_tall:1

The robot is behind `build_hero` and `pose_arms` in `urban/hero.py`, so a new robot model changes one file.

## Base-camp still

`tools/film/blender/basecamp/scene_basecamp.py` builds `~/.cache/hex-film/blend/basecamp.blend`: the Hub
(`tools/film/blender/hub`, DESIGN.md) deployed on a gravel pad by the ranch road at golden hour, cameras
`cam_basecamp_wide` and `cam_basecamp_tall`, crops `basecamp_wide` and `basecamp_tall`:

    blender -b --python tools/film/blender/basecamp/scene_basecamp.py -- --out ~/.cache/hex-film/blend/basecamp.blend
    uv run tools/film/render/cli.py stills --scene basecamp basecamp_wide:1 basecamp_tall:1

The real carrier (`carrier/`) parks outside under the hub's −y wing, on charge (`hub/DESIGN.md`).
