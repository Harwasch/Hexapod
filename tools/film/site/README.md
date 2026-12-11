# The real place

The film's hillside is a real one: the hills above Figueroa Creek in the Santa Ynez Valley, California, just south
of the demo's Oak Bench Ranch outline (`apps/api/app/seed/demo_ranch.json`). Swath centre 34.6845 N, 120.0299 W (UTM
10N 772110 E, 3842070 N), on an open south-facing slope of about 12 % (a fitted plane; the ground rolls over a
shoulder at the north-west corner), with scattered blue oaks and brush to its east and south and a ranch road above.
At the film's sun (16.5 degrees up, true west here) no ridge shades it; `sources.py` says why the first two picks
were dropped.

```sh
uv run --with rasterio,numpy,pyproj python -I tools/film/site/sources.py            # fetch the windows (~60 MB)
heavy uv run --with rasterio,numpy,scipy,pillow,scikit-image python -I tools/film/site/prepare.py
pnpm exec tsx tools/film/timeline/export.ts                                         # world.json, timeline.json
uv run --with pytest,numpy,scipy,scikit-image pytest -q tools/film/site            # tests
```

| File           | What                                                                                                |
| -------------- | --------------------------------------------------------------------------------------------------- |
| `sources.py`   | Where the site is (centre, frame rotation) and the four windows it reads; `--check` verifies hashes |
| `prepare.py`   | Heights on the film's grids, NAIP colour (deshaded, crowns filled), oaks and shrubs → `derived/`    |
| `test_site.py` | The frame, the imagery's sun, crown segmentation, the fill                                          |

The film frame: origin at the swath centre, +x along the contour, +y up the slope (true bearing 357 degrees), +z up.
The engine's sun (low in the west-north-west of that frame) side-lights the slope. Every source, its window, date,
licence and hash: `[[source]]` in `../assets.toml`; credits and the modifications made: `../CREDITS.md`.

Outputs (`~/.cache/hex-film/assets/site/oak-bench/derived/`): `site.json` (heights, oaks, shrubs, the imagery's grass
colour and sun), `naip_near.png` (+-1000 m at 0.5 m) and `naip_far.png` (+-3000 m at 2 m), both with the swales
tinted grey-green, and the terracette maps `terrace_z.png` (16-bit heights) and `terrace_mask.png` (where they run,
and the slope) at 1 m over +-1000 m. The timeline exporter reads
`site.json` and stands the engine's plan, gait and camera rig on its heights (`timeline/src/terrain.ts`); Blender
reads the textures through `world.json` (`blender/world/albedo.py`).
