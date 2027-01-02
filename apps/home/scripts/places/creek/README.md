# Rebuilding the creek

Run in `apps/home`. The bake uses Blender 4.2.3 in background mode on the CPU, Node with this workspace installed and a Python command called `hwpy` with NumPy, SciPy and Pillow. Set `BLENDER` to the executable if it is installed elsewhere. The reference environment has Python 3.14.4, NumPy 2.5.3, SciPy 1.18.1, Pillow 12.3.0 and Node 22.23.3. The builder uses four threads. Keep one build running at a time because the lighting passes share scratch space.

```sh
export CREEK_CACHE="$HOME/.cache/home-places"
export TMPDIR="$CREEK_CACHE/tmp"
mkdir -p "$TMPDIR"
heavy bash scripts/places/creek/rebuild.sh
heavy hwpy scripts/places/creek/check.py models/creek
```

The first run downloads the seven CC0 diffuse images into `$CREEK_CACHE/maps`. Each run checks their SHA-256 hashes. See [sources](../../../concepts/new-places/SOURCES.md). Geometry, scatter, seasonal changes, masks, texture variation and Cycles all have fixed seeds. For a preview, specify one or more of `mar jul dec eve sim` and `--mode quick`. Rebuild `eve` along with `dec` if their common geometry changes.

For a second independent bake, write to a different destination. Run these commands with the same versions of Blender, the image codecs and Python dependencies.

```sh
export CREEK_OUT="$CREEK_CACHE/match"
export CREEK_GRID="$CREEK_CACHE/match-survey.json"
heavy bash scripts/places/creek/rebuild.sh
diff -qr models/creek "$CREEK_OUT"
cmp src/places/creek/survey.json "$CREEK_GRID"
```

For just the speed changes, run the following in the same environment. Each pass builds the two changed meshes, the shared day and evening textures and the survey. Use fresh output directories.

```sh
for n in 1 2; do
  CREEK_OUT="$CREEK_CACHE/speed-$n" CREEK_GRID="$CREEK_CACHE/survey-$n.json" \
    heavy bash scripts/places/creek/rebuild.sh dec eve
done
diff -qr "$CREEK_CACHE/speed-1" "$CREEK_CACHE/speed-2"
cmp "$CREEK_CACHE/survey-1.json" "$CREEK_CACHE/survey-2.json"
for f in dec.mesh gear.mesh dec-2048.webp eve-2048.webp; do
  cmp "models/creek/$f" "$CREEK_CACHE/speed-1/$f"
done
cmp src/places/creek/survey.json "$CREEK_CACHE/survey-1.json"
```

## Coordinates and rendering

- Geometry uses metres, Z up, with a 13 m by 11.96 m footprint. The exporter scales world positions by 5/13. The gear rig works in local metres with the same scale applied by the cast.
- The bed and banks are one continuous triangle grid. The collision survey samples the same diagonal of each quad. The opaque water uses the shaded gravel below it, sky reflections and two moving ripple scales. Stones break the surface. The section extends down to 1.24 m below the path.
- Cycles traces a diffuse grey terrain and the rest of the geometry under a warm sun and sky. OpenImageDenoise filters the ground pass. A second diffuse bake filters direct and indirect illumination along connected edges. The Simulate bake moves all the loose pieces clear of the terrain before computing light so moving them leaves an unmarked floor.
- The atlas holds terrain at the top left, four strips of exposed soil below it and small surface charts down the right. A bent shoot uses an 8 px square of its own for colour and scan coverage. Its column selects one of sixteen 128 px leaf masks in the lower right. The shader, depth passes and picking share the mapping. The colour fills the square past the silhouette. Each mask gets its own coverage adjustment per mip level. At 16, 8 and 4 pixels per shoot, a filtered footprint joins blades into small groups before the coverage adjustment. This uses the same texture lookup in the shader. The green channel tracks whether a scan texel overlaps a leaf, even when several blades fit under one texel. The depth test still uses the visible silhouette. The live cameras affect the top of the land and the stream. The exposed cross-section keeps its own light.
- The encoder uses the page's existing mesh streams. The bounds in each part header are computed after quantisation. `check.py` unpacks the delivered streams, compares the vertices to the source, checks contact, indexed edge closure and overlapping boxes for the loose parts, and enforces the size limits.

## Drawing the wide view

The complete Today mesh ends at `meta.full`. The scanner, depth cameras and CPU hit tests use only this range. The wide orbit uses the `distant` range on eight parts. [distance.py](distance.py) selects fewer overlapping sprays inside the two willow crowns while keeping the bend and the leaf mask on each remaining spray. It also skips buried faces, very small blades and the last sliver of each sedge tip. The poppies keep every triangle. [fieldwork.py](fieldwork.py) provides a simpler log and nursery tray. The other dates and the Simulate mesh have no extra indices.

For an opaque subset, the exporter takes a boolean per triangle and puts the selected triangles first, after lighting. Both views can then share that range. Explicit indices follow the complete mesh for the willows, where blending order matters, and for the two props. The size check counts the entire buffer.

Each moving part uses the same transform for the original, `far_` and `far_shadow_` shapes. [gear.py](gear.py) takes fewer rings around the same limbs, clothes, tools and bird for the wide view. The shadows switch at the same distance as the visible parts, before projection onto land or water. The eight triangles of each wing pair stay at full detail.

In plain daylight only the banks, section, stream and stones need the flow program. The exposed shoots use the existing masked daylight program. The opaque surfaces skip blending and wind calculations. Distant grass and shoots use a bilinear sample on their small colour charts where anisotropy is supported. The leaf mask retains its coverage-adjusted mipmaps. The banks, flowers and close views keep the original anisotropic filtering where supported. Scan, live, evening, glass, date wipes and moving equipment retain the full shader.

## Simulate

`Place.W.sim` has `ground`, `work`, `keep`, `obstacles`, `pickup` and `collection`. All public positions and heights are in page units. Row zero starts at the front edge. The 130 by 120 survey is sampled at 10 cm cell centres. The last row reaches just beyond the back of the slab and stays closed. Codes are 0 for open, 1 for water, 2 for steep slope, 3 for outside the level route and 4 for plant guards.

Each work entry has `at`, `before` and `after`. For example, `sim.restore(parts, new Set([1, 2]))` replaces the first reed and piece of litter with the corresponding two native plants. The set is the whole completion state for that try and can be reset to empty. Each try should use its own parts array and objects. The page retains its current four jobs. No machines are baked into the scene.

## Comparing the other places

The shared comparison defaults to the start of Roadside. For this change use the commit just before Creek optimisation and include Roadside in place of Creek in the comparison list. Run in `apps/home`.

```sh
sed 's/^  "creek",$/  "roadside",/' scripts/places/shared/pixels.mjs |
  heavy taskset -c 2-5 node --input-type=module - "$CREEK_CACHE/compare-speed" 88873355b
```

This builds the original and working pages in scratch and uses intercepted local requests in one Playwright Chromium instance. It drives the normal draw functions at a fixed clock in reduced motion at 1440 × 900, DPR 1. It compares dimensions, painted pixel counts and SHA-256 of all RGBA bytes of the page canvases. The script writes both sets of measurements and `pixels.tsv`. It fails on a blank canvas or any changed capture.

## Timing

Serve the local page with `pnpm exec vite --host 127.0.0.1 --strictPort --port 5298`. Run the [shared timing script](../shared/timing.mjs) on the same cores before and after the change. Use three pairs for the original and five for the final version. Keep other bakes and tests idle.

```sh
# Original
heavy taskset -c 2-5 node scripts/places/shared/timing.mjs creek farm creek farm creek farm
# Final
heavy taskset -c 2-5 node scripts/places/shared/timing.mjs creek farm creek farm creek farm creek farm creek farm
```

Each trial uses a new Chromium instance and the animated Today timeline. Divide elapsed milliseconds by 30 for each mean frame interval. Compare medians by place and viewport. The 390 × 844 run measures software WebGL on the same host. See the [review](../../../concepts/new-places/creek/REVIEW.md#measurements) for the results.
