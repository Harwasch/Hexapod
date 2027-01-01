# iPhone app: smart loading of finished models

Goal: the place viewer shows the whole place coarse at once, sharpens what is near and in
view first, and never goes over its memory ceiling. Same rules as the website.

Reference (branch `claude/feat-smart-loading`, read it first): `apps/web/src/scene/blocks/`
(`pack.ts` the file, `choose.ts` the rules, `blocks.ts` reading, uploading and dropping,
`rows.ts` which element) and `tools/pipeline/block_pack.py`. Test data without any scan in it:
`/mnt/project-files` is not on this machine; make a set with
`tools/pipeline/detail_blocks.py` from branch `claude/feat-detail-blocks` if you need one.

## Build

1. `App/Support/BlockPack.swift`: read the header and index, boxes to Y up, sizes. Plain
   Foundation and simd, no UIKit, so that it compiles and is tested on Linux.
2. `App/Support/BlockChoice.swift`: `choose.ts`, line for line in Double arithmetic, including
   the heap's order on ties. Held to `App/Tests/Fixtures/blocks-cases.json`: `want` and `draw`
   equal in order, `held` and `worst` to 1e-6.
3. `App/Support/BlockLoader.swift` (an actor, Linux-testable with an injected fetch): ranged
   reads of `previews/{version}` (64 KB first, siblings in one request, 4 at once at rest, 1
   while the camera moves), retry after 3 s, drop the least recently wanted childless block to
   make room, cancel reads nobody wants. Only status 206 counts. Blocks are kept in the
   place's existing folder in Caches so that a second visit is offline, deleted with it, at most
   500 MB for all places, oldest first.
4. `PlaceSnapshot.models`: pair each level 0 part with the `mesh-blocks` element
   `real:<sensor>:blocks` whose `evidenceRefs` equal level 0's. No pair: as today.
5. `App/PlaceBlockScene.swift` (iOS only): SceneKit nodes per block under one node per scan, all
   with the same transform; constant lighting; a block is added only once
   `SCNRenderer`/`SCNView.prepare` has finished, and its parent is removed in the same
   transaction. Level 0 stays until the first block stands. Cutaway must act on blocks as it
   does on the level 0 model. Redo the choice when the camera moved, at most 10 times a second,
   off the main thread.
6. Memory: ceiling for all blocks = min(448 MB, 40% of `os_proc_available_memory()` at opening
   plus what is held). On a memory warning halve it until the viewer closes. KTX2 pictures must
   reach Metal compressed (ASTC). GLTFKit2 0.5.9: find out from its source whether it decodes
   EXT_meshopt_compression and KHR_texture_basisu to ASTC and keeps them compressed through
   SceneKit. If it doesn't, say so and use the smallest licence-clean way (meshoptimizer's
   decoder is MIT, Basis Universal's transcoder Apache-2.0); write down what you chose.
7. Any failure leaves today's viewer as it is. Nothing new appears on screen: no text, no
   setting, no progress for blocks.

## Done when

- Linux Swift tests cover 1 to 4: bad files refused, shared cases, never over the ceiling with
  a fake fetch and random camera path, lost reads retried, cancelled reads not counted.
- iOS-only code type-checks as far as this machine allows; list what only a Mac can prove.
- All existing Linux tests of the app pass.

## iPhone implementation

GLTFKit2 0.5.9 ships meshopt, quantization and Basis support. On iPhone its KTX2
path puts a Metal texture straight into the diffuse material. The default ETC1S
files become ETC2, using the ETC1 RGB subset when opaque and EAC for alpha.
UASTC becomes ASTC 4×4. No extra decoder.

Check decoded triangles, dimensions, compressed format and Metal allocation.
Vertices may lie at most 2 mm outside the box. Simplification can remove corners,
so the mesh must span at least half of each axis longer than 5 cm. A bad block
leaves its parent or level 0 visible.

Level 0 stays resident. After it loads, detail gets 40% of available memory,
capped at 448 MiB, halved on each warning. Count geometry twice for CPU and GPU,
and 16 bytes per 4×4 tile at every mip plus 64 KiB per texture for layout.
Opaque ETC uses only 8 bytes per tile. Until preparation ends, also reserve four
file lengths for GLB, BIN, image and KTX input, two geometry copies for meshopt
and packing, and two mip chains for inflation and transcoding.

Layout and camera changes wake the viewer. Choose at most 10 times a second,
aiming at 2 pixels with scale capped at 2. Decode off the main actor, then prepare
both cutaway states on the drawing view, one block at a time. Backgrounding
stops reads, timers and preparation. Keep standing blocks visible and charged
until pressure requires drops. A cancelled preparation stays charged through
its callback.

Xcode must check the SDK imports. A phone must confirm real peak memory,
texture layout, projection, hit tests and smooth swaps. The transaction and node
lifetime tell us when the scene lets go. Only device measurements can show when
SceneKit and Metal release their private buffers.

### Checks before native decoding

- Match the GLB length, magic, version, JSON and BIN chunk types and extents.
  Limit JSON to 64 KiB to bound parser work.
- Require embedded buffers. Check every view range and the combined size of
  fallback buffers against the mesh allowance, with 16 bytes for padding.
- Check the single embedded atlas by its KTX2 bytes. Require Basis format,
  matching dimensions, one 2D face, valid mip count and ranges, and bounded
  inflated bytes. The MIME label and optional extension list do not decide.
- Check meshopt input ranges, mode tags, counts, strides, filter requirements
  and total decoded bytes before GLTFKit2 writes the views.
- Check triangle positions, attribute counts, vector widths, offsets and strides.
  Exclude sparse writes. Charge each attribute use at float width and count
  widened or generated indices. Extra attributes and primitives can fit within
  the same budget. All surfaces must share the atlas.
