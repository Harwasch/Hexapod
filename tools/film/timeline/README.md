# Film timeline

Writes `out/world.json` and `out/timeline.json` from the real-time engine's own modules (`apps/web/src/lab`), so the
film follows the engine's plan and camera rig, standing on the real place (`tools/film/site`: USGS lidar and NAIP
imagery of the hills above Figueroa Creek). `src/terrain.ts` installs the site's height grids as the engine's height
source (`terrain.ts setHeightSource`), read exactly as Blender reads them, so the broom targets, the gait, the feet and
the cameras all sit on the surface Blender meshes. Deterministic: a re-run from the same cache writes the same bytes.
`HEX_FILM_SITE=procedural` exports the engine's own procedural hill instead.

```sh
pnpm exec tsx tools/film/timeline/export.ts
pnpm --filter @twin/web exec vitest run --root ../../tools/film/timeline   # tests
hwpy tools/film/timeline/plot.py ~/Documents/hex-business/offers/v3/qa/film/timeline/topdown.png
```

Everything is in **Blender** coordinates (`blender = (x, -z, y)` of the engine's; +x east, +y north, +z up), metres,
radians unless a name says `Deg`.

## world.json

- `site`: the real place (name, UTM centre, the frame's rotation from true north, NAVD88 datum, the source windows).
- `terrain.grids[]`: `near` (0.5 m), `mid` (2 m), `far` (10 m, 2.6 km across), `hills` (25 m, 6 km
  across), `horizon` (50 m, 14 km across). Each
  `{x0, y0, spacing, nx, ny, heights}`, `heights[j * nx + i]` at `(x0 + i * spacing, y0 + j * spacing)`. Use the finest
  grid that covers a point. Heights are the lidar's, lifted so the swath centre sits where the engine's hill had it.
- `albedo`: the NAIP colour textures (`near`, `far`: cache-relative `file`, `half` width, `px` size), their grass
  colour (`grassLinear`) and the sun they were shot under.
- `oaks[]`: one per tree crown in the imagery: `pos` (trunk base, sunk 0.35 m as the engine sinks it), `crown` (m
  across), `radius`, `scale`, `yaw` (about +z), `species` (`valley`, `blue`, `valley-wide`; `oakShapes[]` gives each
  one's size and colours), `form`, `wide`, `tall`, `lean` about `leanAxis`, `tone`, `warm`. None reaches the swath.
- `shrubs[]`: coyote brush and chaparral where the imagery shows dark brush, within 700 m: `pos`, `scale`, `yaw`.
- `broom[]`: `id` (the plan's target index, used by pull events), `pos`, `scale`, `yaw`, `row`, `pulledAtSim`.
- `swath` `{x0, x1, y0, y1, acres}`, `rowSpacing`, `rows[]` `{row, y, from, to, dir}` (the order the robot walks them).

## timeline.json

- `fps` 24, `crops` (wide 1920x1080, tall 1080x1920), `sensor` (Blender sensor fit `VERTICAL`, 24 mm; `lens` follows).
- `sun`: `toSun` unit vector, `elevationDeg`, `azimuthDeg` (compass), `color`.
- `chapters[]`: `{name, start, frames, hold, seconds}`; global frame = `start + local`. `seconds` is the player's
  authored time at 1x. `map` has `source`: it is that frame held, so it is not rendered again.
- `frames[]` (one per global frame):
  - `chapter`, `u` (0..1 through the chapter), `t` (sim seconds);
  - `camera.{wide,tall}`: `pos`, `look`, `fov` (vertical, degrees), `lens` (mm);
  - `robot.root` (ground under the body centre) and `robot.heading` (about +z; 0 faces +x);
  - `robot.body`: `pos`, `quat` (w, x, y, z; world), `pitch` (nose up +), `roll` (left side up +). Body frame:
    x forward, y left, z up;
  - `robot.gait`: `phase` (0..1 per full tripod cycle), `standing` tripod (0 or 1, see `robot.tripod`), `envelope`
    (0 at stops), `walking`;
  - `robot.feet[6]`: ankle `pos`, `planted`, `hold` (the same number for one stance on one foothold; a planted foot's
    `pos` is constant while `hold` is). Order: front-left, mid-left, rear-left, rear-right, mid-right, front-right;
  - `robot.pull`: `{plant, phase}` or `null`; phase marks are in `robot.pullPhases`;
  - `pulled`, `acres`, `acresLabel` (formatted as the engine's counter).
- `pulls[]`: every pull, `plant`, `row`, `sim {start, end}` and fractional global frames `reachStart`, `grip`, `lift`,
  `drop`, `end`, plus every phase mark in `marks`.
- `robot`: hips, nominal feet, tripod groups, leg, arm and mast dimensions (from `world/rover.ts`).
- `clock`: the chase's effective sim rates and the overview's rows-per-second budget.

## Chapters

| Chapter  | Frames |  Seconds | Sim time                                                                 |
| -------- | -----: | -------: | ------------------------------------------------------------------------ |
| opening  |      1 |   1 hold | 0                                                                        |
| descent  |     84 |      3.5 | 0 (the robot waits at the row start)                                     |
| chase    |    204 |      8.5 | 0 to 13.2 s: two whole pulls at 1.27x (3 s each), walking at 3.1x        |
| overview |    216 |        9 | to the end of the pass: about 1 row/s for 3 rows, up to 7.8 rows/s, stop |
| map      |      1 | 1.5 hold | the end (overview's last frame, not re-rendered)                         |
| end      |     24 |        1 | the end; the camera rises 6 m                                            |

530 frames per crop, 529 rendered (the map reuses one): 1,058 for both crops.
