/**
 * The Spark back-end of the scan renderer (ScanRendererHost): three.js with Spark's splat
 * renderer drawing the tiles the streamer chose, as they are.
 *
 * Two things Spark does by default are off here:
 *
 * - **Its own level of detail.** `lod: true` had Spark build a merged tree over every tile and
 *   draw at most `lodSplatCount` splats from all of them, which put a second, coarser level of
 *   detail on top of the tileset's own: blocks of merged, grid-aligned splats where the
 *   tileset had sent the real ones, and a tree to build (one tile at a time, in Spark's
 *   worker) before a new tile could show. The tileset already is a level-of-detail hierarchy,
 *   and the streamer picks from it within the budget, so Spark draws what it is given.
 * - **16-bit positions.** Spark's packed splats keep centres as half floats, which are 6 cm
 *   apart at 64-128 m from the origin -- and a tile's splats are in the scan's frame, up to a
 *   hundred metres out: a visible lattice. `extSplats` keeps them as 32-bit floats.
 *
 * A tile the packer gave a frame of its own (a scan wider than SPZ's +/-2048 m: `TileNode.offset`)
 * is drawn at that offset (sparkStream.ts `loadSplatTile`); its centres are digested and picked
 * in the scan's frame, the offset added (`siteFramePositions`), and a placement (`place`) moves
 * the tile from there.
 *
 * The scan's objects: each tile's SPZ centres are digested as it loads (`spzPickData`, the
 * checksum `instances.json` and `skin.json` key their per-splat data by), and once the scan
 * has instances or a skin every tile so listed gets a world modifier (a Spark dyno) that reads
 * its splat's instance id, skin id and weight row from per-tile textures and the shared
 * tables, and applies what CesiumJS and PlayCanvas apply: the motion (scanMotion.ts: skins and
 * rigid motions, the covariance through the motion's linear part) and the hide-and-highlight
 * rule (scanInstances.ts). A change has Spark regenerate only the tiles holding what changed.
 * Spark sorts what its generators output, so a moved splat is sorted where it is drawn.
 *
 * An inferred layer's tile (`loadLayer`, scanLayers.ts) is a mesh like any other, sorted with
 * the scan's, but bound to none of its objects and left out of picking; its world modifier
 * draws its look (layerLook.ts), generated again as the eye moves past its view cones' step.
 *
 * Confidence and Data age (cellModifier.ts) are one more dyno in the same world modifier, on
 * every tile of the scan: the shared cell look (lib/cellLook.ts) reading the view's texture at
 * one level of the grid per tile, picked from the eye as each frame is drawn -- the tile
 * generated again only when its level steps. A layer's tiles go grey under either view.
 *
 * Drawn on demand: Spark has no loop of its own -- it sorts in a worker when a frame is drawn
 * and the view or the splats changed -- and says when a sort it started has finished
 * (`onDirty`), which is when the host draws the frame that shows it (overlayFrames.ts); what
 * it says while a frame is being drawn is that frame's, and asks for none. A tile's centres are
 * digested within the main thread's frame budget (`hooks.work`).
 */

import { dyno, SparkRenderer, type SplatMesh } from "@sparkjsdev/spark";
import * as THREE from "three";

import { checksumPositions } from "@twin/world";

import { CELL_TEXTURE_WIDTH } from "@/lib/cellGrid";
import { CELL_LOOK_GLSL, type CellLookView } from "@/lib/cellLook";
import { tileInstanceIds, type InstancesDoc } from "@/lib/instances";
import { tileSkin, type SkinDoc } from "@/lib/skin";
import type { PickTile } from "@/lib/splatPick";
import { gunzip, siteFramePositions, spzPickDataOf } from "@/lib/spzPositions";
import { loadSplatTile } from "@/view/sparkStream";

import { INSTANCE_TEXTURE_WIDTH } from "../splatInstances";
import {
  CELL_TILE_GLSL,
  cellFillOf,
  CellTiles,
  type CellTileSample,
  type CellTileUniforms,
} from "./cellModifier";
import {
  coneEye,
  eyeMoved,
  LAYER_LOOK_GLSL,
  layerEye,
  layerUniforms,
  type LayerCones,
  type LayerLook,
} from "./layerLook";
import type { InstanceStyle } from "./scanInstances";
import { reportScanCellView, watchScanCellView } from "./scanCellView";
import { MOTION_TEXTURE_WIDTH, SCAN_MOTION_GLSL, type ScanMotion } from "./scanMotion";
import type { BackendHooks, ScanBackend, ScanPose } from "./types";

/** Splats a row of a tile's per-splat textures holds (one a texel). */
const SPARK_SPLATS_WIDTH = 4096;

/**
 * The modifier as one function of Spark's dyno globals: its tables are parameters, so the
 * shared GLSL takes them by name. `hasIds` and `hasSkin` say which per-splat textures are real.
 */
export const SPARK_MOTION_GLSL = `
${SCAN_MOTION_GLSL}
void hexapodSparkModify(
    int index, inout vec3 center, inout vec3 scales, inout vec4 quaternion, inout vec4 rgba,
    bool hasIds, bool hasSkin, highp usampler2D ids, highp usampler2D skins,
    highp usampler2D weights, bool wide, highp usampler2D weights2,
    highp sampler2D uInstanceState, vec4 uInstanceParams,
    vec4 uInstanceTint, vec4 uInstanceDim, highp sampler2D handles, highp usampler2D slots,
    highp sampler2D poses, vec4 motion, vec4 extra) {
    ivec2 at = ivec2(index % ${String(SPARK_SPLATS_WIDTH)}, index / ${String(SPARK_SPLATS_WIDTH)});
    uint id = hasIds ? texelFetch(ids, at, 0).r : 0u;
    if (motion.x > 0.5 || motion.z > 0.5) {
        vec3 delta = vec3(0.0);
        mat3 linear = mat3(0.0);
        if (hasSkin) {
            hexapodSkinMotion(handles, texelFetch(skins, at, 0).r, texelFetch(weights, at, 0),
                              wide ? texelFetch(weights2, at, 0) : uvec4(0u), motion, extra.x,
                              center, delta, linear);
        }
        if (hasIds) {
            hexapodRigidMotion(slots, poses, id, motion, center, delta, linear);
        }
        center += delta;
        if (extra.y > 0.5) {
            hexapodCovariance(mat3(1.0) + linear, quaternion, scales);
        }
    }
    if (uInstanceParams.x < 0.5) {
        return;
    }
    vec4 state = vec4(0.0);
    if (id != 0u && float(id) <= uInstanceParams.y) {
        int i = int(id);
        state = texelFetch(uInstanceState, ivec2(i & ${String(INSTANCE_TEXTURE_WIDTH - 1)}, i >> ${String(Math.log2(INSTANCE_TEXTURE_WIDTH))}), 0);
    }
    if (state.r > 0.5) {
        rgba = vec4(rgba.rgb, 0.0);
        return;
    }
    if (uInstanceParams.z < 0.5) {
        return;
    }
    if (state.g > 0.5) {
        rgba = vec4(mix(rgba.rgb, uInstanceTint.rgb, uInstanceTint.a) + 0.06, rgba.a);
        return;
    }
    rgba = vec4(rgba.rgb * uInstanceDim.x, rgba.a * uInstanceDim.y);
}
`;

/** The dyno uniforms one inferred layer's tile reads its look from (layerLook.ts). */
function layerDynos() {
  return {
    frame: dyno.dynoMat4(new THREE.Matrix4()),
    tint: dyno.dynoVec4(new THREE.Vector4()),
    pattern: dyno.dynoVec4(new THREE.Vector4()),
    cones: dyno.dynoSampler2D(new THREE.DataTexture(new Uint8Array(4), 1, 1)),
    grid: dyno.dynoVec4(new THREE.Vector4()),
    dims: dyno.dynoVec4(new THREE.Vector4(1, 1, 1, 1)),
    eye: dyno.dynoVec4(new THREE.Vector4()),
  };
}

/**
 * An inferred layer's tile's world modifier: its look on the colour (`LAYER_LOOK_GLSL`), with
 * the splat's centre in the world -- the scan's frame, where it is placed -- and grey first
 * while Confidence or Data age is drawn (`fill`): a layer has no capture evidence.
 */
function layerModifier(
  uniforms: ReturnType<typeof layerDynos>,
  instances: {
    params: dyno.DynoVec4<THREE.Vector4, string>;
    dim: dyno.DynoVec4<THREE.Vector4, string>;
    fill: dyno.DynoVec4<THREE.Vector4, string>;
  },
): dyno.Dyno<{ gsplat: typeof dyno.Gsplat }, { gsplat: typeof dyno.Gsplat }> {
  return dyno.dynoBlock({ gsplat: dyno.Gsplat }, { gsplat: dyno.Gsplat }, ({ gsplat }) => {
    if (!gsplat) throw new Error("No gsplat input");
    const look = new dyno.Dyno({
      inTypes: {
        gsplat: dyno.Gsplat,
        frame: "mat4",
        tint: "vec4",
        pattern: "vec4",
        cones: "sampler2D",
        grid: "vec4",
        dims: "vec4",
        eye: "vec4",
        params: "vec4",
        dim: "vec4",
        fill: "vec4",
      },
      outTypes: { gsplat: dyno.Gsplat },
      globals: () => [LAYER_LOOK_GLSL, CELL_LOOK_GLSL],
      statements: ({ inputs, outputs }) => {
        const out = String(outputs.gsplat);
        const i = (name: keyof typeof inputs): string => String(inputs[name]);
        return [
          `${out} = ${i("gsplat")};`,
          `if (${i("fill")}.x > 0.5) { ${out}.rgba = hexapodCellGrey(${out}.rgba); }`,
          `${out}.rgba = hexapodLayerColor(${i("gsplat")}.center, ${out}.rgba, ${i("frame")}, ${i("tint")}, ${i("pattern")}, ${i("cones")}, ${i("grid")}, ${i("dims")}, ${i("eye")}, hexapodLayerDim(${i("params")}, ${i("dim")}));`,
        ];
      },
    });
    return { gsplat: look.apply({ gsplat, ...uniforms, ...instances }).gsplat };
  });
}

/** The dyno inputs of the cell look (cellModifier.ts): shared, and one tile's level. */
interface CellInputs {
  grid: dyno.DynoSampler2D<string, THREE.DataTexture>;
  rule: dyno.DynoVec4<THREE.Vector4, string>;
  level: dyno.DynoVec4<THREE.Vector4, string>;
  tile: dyno.DynoVec4<THREE.Vector4, string>;
}

/** The cell look as a dyno, applied to `gsplat` (the scan's frame: a world modifier's). */
function cellStep(gsplat: dyno.DynoVal<typeof dyno.Gsplat>, inputs: CellInputs) {
  const look = new dyno.Dyno({
    inTypes: {
      gsplat: dyno.Gsplat,
      grid: "sampler2D",
      rule: "vec4",
      level: "vec4",
      tile: "vec4",
    },
    outTypes: { gsplat: dyno.Gsplat },
    globals: () => [CELL_TILE_GLSL],
    statements: ({ inputs: named, outputs }) => {
      const out = String(outputs.gsplat);
      const i = (name: keyof typeof named): string => String(named[name]);
      return [
        `${out} = ${i("gsplat")};`,
        `${out}.rgba = hexapodCellTile(${i("gsplat")}.center, ${i("gsplat")}.rgba, ${i("grid")}, ${i("rule")}, ${i("level")}, ${i("tile")});`,
      ];
    },
  });
  return look.apply({ gsplat, ...inputs }).gsplat;
}

/** One tile's binding to the scan's objects. */
interface SparkTile {
  checksum: string;
  count: number;
  /** The instances doc its ids were written from, whether it lists the tile, the ids. */
  doc: InstancesDoc | null;
  matched: boolean;
  ids: THREE.DataTexture | null;
  idSet: ReadonlySet<number>;
  /** The skin doc its skin textures were written from, and the skins it holds. */
  skinDoc: SkinDoc | null;
  skins: THREE.DataTexture | null;
  weights: THREE.DataTexture | null;
  /** A wide row's second texel (a file with a skin of more than 16 handles). */
  weights2: THREE.DataTexture | null;
  skinSet: ReadonlySet<number>;
  /** Whether it has a modifier (built from its textures as they are now). */
  modified: boolean;
  /** The tile's splats for picking, in its own order (cesium/sceneSelect). */
  pick: PickTile;
  /** Where `place` last put the tile (a split object at its pose), or null at rest. */
  placement: THREE.Matrix4 | null;
  /** `pick` at `placement`: made on first need, so a moving object costs no copy a frame. */
  placedPick: PickTile | null;
}

/** `pick` moved by `matrix` (a split object's placement in the scan frame). */
function placedPickTile(pick: PickTile, matrix: THREE.Matrix4): PickTile {
  const positions = new Float32Array(pick.positions.length);
  const point = new THREE.Vector3();
  for (let i = 0; i < pick.count; i++) {
    point.fromArray(pick.positions, i * 3).applyMatrix4(matrix);
    point.toArray(positions, i * 3);
  }
  return { ...pick, positions };
}

/** A per-tile texture: one splat a texel, `SPARK_SPLATS_WIDTH` a row. */
function splatTexture(count: number, channels: 1 | 4, data?: Uint32Array): THREE.DataTexture {
  const rows = Math.max(1, Math.ceil(count / SPARK_SPLATS_WIDTH));
  const words = new Uint32Array(SPARK_SPLATS_WIDTH * rows * channels);
  if (data) words.set(data.subarray(0, Math.min(data.length, words.length)));
  const texture = new THREE.DataTexture(
    words,
    SPARK_SPLATS_WIDTH,
    rows,
    channels === 1 ? THREE.RedIntegerFormat : THREE.RGBAIntegerFormat,
    THREE.UnsignedIntType,
  );
  texture.internalFormat = channels === 1 ? "R32UI" : "RGBA32UI";
  texture.needsUpdate = true;
  return texture;
}

/** A shared table: `MOTION_TEXTURE_WIDTH` texels a row, RGBA32F or RGBA32UI. */
function tableTexture(data: Float32Array | Uint32Array, rows: number): THREE.DataTexture {
  const float = data instanceof Float32Array;
  const texture = new THREE.DataTexture(
    data.slice(),
    MOTION_TEXTURE_WIDTH,
    rows,
    float ? THREE.RGBAFormat : THREE.RGBAIntegerFormat,
    float ? THREE.FloatType : THREE.UnsignedIntType,
  );
  texture.internalFormat = float ? "RGBA32F" : "RGBA32UI";
  texture.needsUpdate = true;
  return texture;
}

export function createBackend(
  canvas: HTMLCanvasElement,
  _budget: number,
  hooks: BackendHooks,
): Promise<ScanBackend<SplatMesh>> {
  const renderer = new THREE.WebGLRenderer({
    canvas,
    alpha: true,
    antialias: false,
    premultipliedAlpha: true,
    powerPreference: "high-performance",
    preserveDrawingBuffer: hooks.preserveDrawingBuffer === true,
  });
  renderer.setClearColor(0x000000, 0);
  const scene = new THREE.Scene();
  /** Inside `renderer.render`: what Spark says there is about the frame being drawn. */
  let drawing = false;
  // A sort finished: the next frame shows it. Spark says so as well while a frame it draws
  // regenerates the splats (`onBeforeRender`), which is no reason for another: that frame draws
  // the new splats, and new tiles come in with the sort that lands them, which says so. Asked
  // for, the next frame regenerated again -- Spark does whenever the camera is away from where
  // the sort in flight was taken -- and asked again: a still view after a move drew the same
  // frame every display frame until that sort landed, seconds under a software GPU.
  const spark = new SparkRenderer({
    renderer,
    enableLod: false,
    onDirty: () => {
      if (!drawing) hooks.frameWanted();
    },
  });
  scene.add(spark);
  const camera = new THREE.PerspectiveCamera();
  const target = new THREE.Vector3();
  const direction = new THREE.Vector3();
  const placement = new THREE.Matrix4();
  const placedScale = new THREE.Vector3();
  /** Each tile's frame in the scan's (`TileNode.offset`), for a tile that has one. */
  const offsets = new WeakMap<SplatMesh, [number, number, number]>();
  const shiftBy = new THREE.Matrix4();
  let size = { width: 0, height: 0, pixelRatio: 0 };

  // The shared tables and numbers, as dyno uniforms every tile's modifier reads.
  const tiles = new Map<SplatMesh, SparkTile>();
  /** Tiles on screen now (added, not removed). */
  const shown = new Set<SplatMesh>();
  let style: InstanceStyle | null = null;
  let motion: ScanMotion | null = null;
  let stateTexture: THREE.DataTexture | null = null;
  const emptyUint = splatTexture(1, 4);
  const emptyFloat = tableTexture(new Float32Array(MOTION_TEXTURE_WIDTH * 4), 1);
  const emptySplats = splatTexture(1, 1);
  const state = dyno.dynoSampler2D(new THREE.DataTexture(new Uint8Array(4), 1, 1));
  const params = dyno.dynoVec4(new THREE.Vector4());
  const tint = dyno.dynoVec4(new THREE.Vector4());
  const dim = dyno.dynoVec4(new THREE.Vector4(1, 1, 0, 0));
  const handles = dyno.dynoSampler2D(emptyFloat);
  const slots = dyno.dynoUsampler2D(emptyUint);
  const poses = dyno.dynoSampler2D(emptyFloat);
  const motionParams = dyno.dynoVec4(new THREE.Vector4());
  const motionExtra = dyno.dynoVec4(new THREE.Vector4(0, 1, 0, 0));
  let redrawn = 0;

  /**
   * A tile's world modifier: the objects' motion and rule from its textures (a `tile` that
   * carries ids or a skin), then the cell look (`cell`, while a view is drawn), or either.
   */
  const modifierFor = (
    tile: SparkTile | undefined,
    cell: CellInputs | null,
  ): dyno.Dyno<{ gsplat: typeof dyno.Gsplat }, { gsplat: typeof dyno.Gsplat }> => {
    const objects = tile !== undefined && (tile.doc !== null || tile.skins !== null);
    const ids = dyno.dynoUsampler2D(tile?.ids ?? emptySplats);
    const skins = dyno.dynoUsampler2D(tile?.skins ?? emptySplats);
    const weights = dyno.dynoUsampler2D(tile?.weights ?? emptyUint);
    const weights2 = dyno.dynoUsampler2D(tile?.weights2 ?? emptyUint);
    const hasIds = (tile?.ids ?? null) !== null;
    const hasSkin = (tile?.skins ?? null) !== null;
    const wide = hasSkin && (tile?.weights2 ?? null) !== null;
    return dyno.dynoBlock({ gsplat: dyno.Gsplat }, { gsplat: dyno.Gsplat }, ({ gsplat }) => {
      if (!gsplat) throw new Error("No gsplat input");
      if (!objects) return { gsplat: cell ? cellStep(gsplat, cell) : gsplat };
      const rule = new dyno.Dyno({
        inTypes: {
          gsplat: dyno.Gsplat,
          ids: "usampler2D",
          skins: "usampler2D",
          weights: "usampler2D",
          weights2: "usampler2D",
          state: "sampler2D",
          params: "vec4",
          tint: "vec4",
          dim: "vec4",
          handles: "sampler2D",
          slots: "usampler2D",
          poses: "sampler2D",
          motion: "vec4",
          extra: "vec4",
        },
        outTypes: { gsplat: dyno.Gsplat },
        globals: () => [SPARK_MOTION_GLSL],
        statements: ({ inputs, outputs }) => {
          const out = String(outputs.gsplat);
          const i = (name: keyof typeof inputs): string => String(inputs[name]);
          return [
            `${out} = ${i("gsplat")};`,
            `hexapodSparkModify(${i("gsplat")}.index, ${out}.center, ${out}.scales, ${out}.quaternion, ${out}.rgba, ${String(hasIds)}, ${String(hasSkin)}, ${i("ids")}, ${i("skins")}, ${i("weights")}, ${String(wide)}, ${i("weights2")}, ${i("state")}, ${i("params")}, ${i("tint")}, ${i("dim")}, ${i("handles")}, ${i("slots")}, ${i("poses")}, ${i("motion")}, ${i("extra")});`,
          ];
        },
      });
      const moved = rule.apply({
        gsplat,
        ids,
        skins,
        weights,
        weights2,
        state,
        params,
        tint,
        dim,
        handles,
        slots,
        poses,
        motion: motionParams,
        extra: motionExtra,
      }).gsplat;
      return { gsplat: cell ? cellStep(moved, cell) : moved };
    });
  };

  /** The scan's tiles under a cell view, and the levels they read (cellModifier.ts). */
  const cells = new CellTiles<SplatMesh>();
  const emptyCellGrid = new THREE.DataTexture(new Uint8Array(4), 1, 1);
  emptyCellGrid.needsUpdate = true;
  const cellGrid = dyno.dynoSampler2D(emptyCellGrid);
  const cellRule = dyno.dynoVec4(new THREE.Vector4());
  /** `(1, 0, 0, 0)` while a cell view is drawn: what has a layer's tiles drawn grey. */
  const cellFill = dyno.dynoVec4(new THREE.Vector4());
  const cellLevels = new Map<SplatMesh, { level: CellInputs["level"]; tile: CellInputs["tile"] }>();
  /** What each tile's world modifier is built for now (objects, cell look), if it has one. */
  const modifiedAs = new Map<SplatMesh, string>();

  /** Writes a tile's level into its cell dynos, made on first need. */
  const writeLevel = (mesh: SplatMesh, uniforms: CellTileUniforms): CellInputs => {
    let own = cellLevels.get(mesh);
    if (!own) {
      own = { level: dyno.dynoVec4(new THREE.Vector4()), tile: dyno.dynoVec4(new THREE.Vector4()) };
      cellLevels.set(mesh, own);
    }
    own.level.value.fromArray(uniforms.level);
    own.tile.value.fromArray(uniforms.tile);
    return { grid: cellGrid, rule: cellRule, ...own };
  };

  /** The instances whose ids tiles carry: hide and highlight's, or the motion's. */
  const instancesDoc = (): InstancesDoc | null => style?.doc ?? motion?.instances ?? null;

  /**
   * Writes what the tile needs for the current style, motion and cell view -- a new per-splat
   * texture, or the cell look put on or taken off, builds its modifier again -- and has Spark
   * regenerate it. `tile` is undefined for a tile with no binding to the scan's objects.
   */
  const bind = (mesh: SplatMesh, tile: SparkTile | undefined): void => {
    let replaced = false;
    const doc = instancesDoc();
    if (tile && doc && tile.doc !== doc) {
      const found = tileInstanceIds(doc, tile.checksum);
      const listed = found?.length === tile.count ? found : undefined;
      tile.ids?.dispose();
      tile.ids = listed ? splatTexture(tile.count, 1, listed) : null;
      tile.idSet = new Set(listed ?? []);
      tile.doc = doc;
      tile.matched = listed !== undefined;
      replaced = true;
    }
    const skinDoc = motion?.skin ?? null;
    if (tile && skinDoc && tile.skinDoc !== skinDoc) {
      tile.skinDoc = skinDoc;
      const found = tileSkin(skinDoc, tile.checksum);
      const skinSet = new Set<number>();
      const fits = found?.skins.length === tile.count;
      if (fits) for (const id of found.skins) if (id !== 0) skinSet.add(id);
      tile.skins?.dispose();
      tile.weights?.dispose();
      tile.weights2?.dispose();
      const skinned = fits && skinSet.size > 0;
      tile.skins = skinned ? splatTexture(tile.count, 1, found.skins) : null;
      tile.weights = skinned ? splatTexture(tile.count, 4, found.words) : null;
      tile.weights2 = skinned && found.words2 ? splatTexture(tile.count, 4, found.words2) : null;
      tile.skinSet = skinSet;
      replaced = true;
    }
    const objects = tile !== undefined && (tile.doc !== null || tile.skins !== null);
    const uniforms = cells.drawing ? cells.uniforms(mesh) : undefined;
    const as = objects || uniforms ? `${String(objects)}|${String(uniforms !== undefined)}` : null;
    const before = modifiedAs.get(mesh) ?? null;
    if (as === null && before === null) return;
    if (replaced || as !== before) {
      if (tile) tile.modified = objects;
      if (as === null) {
        modifiedAs.delete(mesh);
        mesh.worldModifier = undefined;
      } else {
        modifiedAs.set(mesh, as);
        mesh.worldModifier = modifierFor(tile, uniforms ? writeLevel(mesh, uniforms) : null);
      }
      mesh.updateGenerator();
    }
    mesh.updateVersion();
  };

  /**
   * Draws `view` -- Confidence or Data age, its texture and the grid's rule -- on every tile of
   * the scan, or the photo again with null (cellModifier.ts); a layer's tiles grey while one is
   * drawn. Each tile is generated again once.
   */
  const setCellView = (view: CellLookView | null): void => {
    const before = cells.view;
    if (!cells.setView(view)) return;
    // Photo frees the grid's texture; the dyno reads its 1 x 1 stand-in meanwhile.
    if (!view && cellGrid.value !== emptyCellGrid) {
      cellGrid.value.dispose();
      cellGrid.value = emptyCellGrid;
    }
    if (view && (view.rows !== before?.rows || cellGrid.value === emptyCellGrid)) {
      const texture = new THREE.DataTexture(
        view.rows.data,
        CELL_TEXTURE_WIDTH,
        view.rows.height,
        THREE.RGFormat,
        THREE.UnsignedByteType,
      );
      texture.needsUpdate = true;
      if (cellGrid.value !== emptyCellGrid) cellGrid.value.dispose();
      cellGrid.value = texture;
    }
    cellRule.value.fromArray(cells.rule);
    cellFill.value.fromArray(cellFillOf(view));
    for (const mesh of cells.meshes()) {
      const uniforms = cells.uniforms(mesh);
      if (uniforms) writeLevel(mesh, uniforms);
      bind(mesh, tiles.get(mesh));
    }
    for (const mesh of layers.keys()) mesh.updateVersion();
    hooks.frameWanted();
  };

  /** A tile's own splats in the scan's frame, for the cell view's reading (`CellTiles`). */
  const cellSample = (mesh: SplatMesh): CellTileSample | null => {
    const tile = tiles.get(mesh);
    if (!tile) return null;
    const positions = tile.pick.positions;
    return {
      count: tile.count,
      at: (i, out) => {
        out[0] = positions[i * 3] ?? 0;
        out[1] = positions[i * 3 + 1] ?? 0;
        out[2] = positions[i * 3 + 2] ?? 0;
      },
    };
  };

  const setInstances = (next: InstanceStyle | null): void => {
    style = next;
    if (next) {
      if (stateTexture?.image.height !== next.rows) {
        stateTexture?.dispose();
        stateTexture = new THREE.DataTexture(
          new Uint8Array(next.state.length),
          INSTANCE_TEXTURE_WIDTH,
          next.rows,
          THREE.RGBAFormat,
          THREE.UnsignedByteType,
        );
        state.value = stateTexture;
      }
      (stateTexture.image.data as Uint8Array).set(next.state);
      stateTexture.needsUpdate = true;
      params.value.set(...next.params);
      tint.value.set(...next.tint);
      dim.value.set(...next.dim);
    } else {
      params.value.set(0, 0, 0, 0);
    }
    for (const [mesh, tile] of tiles) bind(mesh, tile);
    // A layer's tiles are dimmed with the rest while an object is highlighted (layerLook.ts).
    for (const mesh of layers.keys()) mesh.updateVersion();
  };

  /** Puts `data` in the shared table behind `uniform`, in a new texture when it grew. */
  const upload = (
    uniform: { value: THREE.DataTexture },
    data: Float32Array | Uint32Array,
    rows: number,
    empty: THREE.DataTexture,
  ): void => {
    const current = uniform.value;
    if (current !== empty && current.image.height === rows) {
      (current.image.data as typeof data).set(data);
      current.needsUpdate = true;
      return;
    }
    if (current !== empty) current.dispose();
    uniform.value = tableTexture(data, rows);
  };

  const setMotion = (next: ScanMotion | null): void => {
    const before = motion;
    motion = next;
    if (next) {
      upload(handles, next.handles, next.handleRows, emptyFloat);
      upload(slots, next.slots, next.slotRows, emptyUint);
      upload(poses, next.poses, next.poseRows, emptyFloat);
      motionParams.value.set(...next.params);
      motionExtra.value.set(...next.extra);
    } else {
      motionParams.value.set(0, 0, 0, 0);
    }
    const covarianceChanged = (before?.extra[1] ?? 1) !== (next?.extra[1] ?? 1);
    for (const [mesh, tile] of tiles) {
      // Motion switched on or off, or a new document: every tile binds again.
      const rebind =
        next === null ||
        before === null ||
        (next.skin !== null && tile.skinDoc !== next.skin) ||
        (next.instances !== null && tile.doc !== next.instances && style === null);
      const touched =
        rebind ||
        covarianceChanged ||
        [...next.changedSkins].some((id) => tile.skinSet.has(id)) ||
        [...next.changedIds].some((id) => tile.idSet.has(id));
      if (!touched) continue;
      if (rebind) bind(mesh, tile);
      else if (tile.modified) mesh.updateVersion();
      if (tile.modified) redrawn += 1;
    }
  };

  /**
   * The tiles of inferred layers (scanLayers.ts): bound to none of the scan's objects, each
   * with its own world modifier reading its layer's look (layerLook.ts) from dyno uniforms,
   * and the eye it was last worked out from.
   */
  const layers = new Map<
    SplatMesh,
    {
      look: LayerLook;
      uniforms: ReturnType<typeof layerDynos>;
      lastEye: number[] | null;
      centre: number[];
    }
  >();
  /** Each layer's view cones, uploaded once whatever number of its tiles are drawn. */
  const coneTextures = new Map<LayerCones, THREE.DataTexture>();
  const emptyCones = new THREE.DataTexture(new Uint8Array(4), 1, 1);
  emptyCones.needsUpdate = true;
  /** The eye of the last frame drawn (the scan's frame): a layer added later starts from it. */
  let lastPoseEye: [number, number, number] | null = null;

  const coneTexture = (cones: LayerCones | null): THREE.DataTexture => {
    if (!cones) return emptyCones;
    let texture = coneTextures.get(cones);
    if (!texture) {
      texture = new THREE.DataTexture(
        cones.data,
        cones.data.length / 4 / cones.height,
        cones.height,
        THREE.RGBAFormat,
        THREE.UnsignedByteType,
      );
      texture.needsUpdate = true;
      coneTextures.set(cones, texture);
    }
    return texture;
  };

  const releaseCones = (cones: LayerCones | null): void => {
    if (!cones) return;
    for (const state of layers.values()) if (state.look.cones === cones) return;
    coneTextures.get(cones)?.dispose();
    coneTextures.delete(cones);
  };

  /** Sets a layer's uniforms from its look, and the eye (the scan's frame). */
  const writeLook = (
    uniforms: ReturnType<typeof layerDynos>,
    look: LayerLook,
    eye: readonly number[],
  ): void => {
    const values = layerUniforms(look);
    uniforms.frame.value.fromArray(values.frame);
    uniforms.tint.value.fromArray(values.tint);
    uniforms.pattern.value.fromArray(values.pattern);
    uniforms.cones.value = coneTexture(look.cones);
    uniforms.grid.value.fromArray(values.grid);
    uniforms.dims.value.fromArray(values.dims);
    uniforms.eye.value.fromArray(coneEye(look, eye));
  };

  const backend: ScanBackend<SplatMesh> = {
    name: "spark",
    loadFactor: 1,
    loadLayer: async (tilesetUrl, tile, signal) => {
      const { mesh } = await loadSplatTile(tilesetUrl, tile, {
        lod: false,
        extSplats: true,
        signal,
      });
      if (mesh.maxSh > hooks.maxShDegree) {
        mesh.maxSh = hooks.maxShDegree;
        mesh.updateGenerator();
      }
      if (tile.offset) offsets.set(mesh, tile.offset);
      return mesh;
    },
    setLayerLook: (mesh, look) => {
      let state = layers.get(mesh);
      const previous = state?.look.cones ?? null;
      if (!state) {
        const uniforms = layerDynos();
        state = { look, uniforms, lastEye: null, centre: [0, 0, 0] };
        // How far the eye is from the tile (`eyeMoved`): its box in the layer's root frame,
        // moved by the tile's offset. The eye is taken into that frame to be measured
        // (`layerEye`): a pose's is in the scan's, which a placement can turn and move.
        const box = mesh.getBoundingBox(true);
        const [ox, oy, oz] = offsets.get(mesh) ?? [0, 0, 0];
        if (!box.isEmpty())
          state.centre = box
            .getCenter(new THREE.Vector3())
            .add(new THREE.Vector3(ox, oy, oz))
            .toArray();
        layers.set(mesh, state);
        mesh.worldModifier = layerModifier(uniforms, { params, dim, fill: cellFill });
        mesh.updateGenerator();
      }
      state.look = look;
      state.lastEye = lastPoseEye ? layerEye(look, lastPoseEye) : null;
      writeLook(state.uniforms, look, lastPoseEye ?? [0, 0, 0]);
      mesh.updateVersion();
      if (previous !== look.cones) releaseCones(previous);
    },
    load: async (tilesetUrl, tile, signal) => {
      const { mesh, bytes } = await loadSplatTile(tilesetUrl, tile, {
        lod: false,
        extSplats: true,
        signal,
      });
      // Bands above the device's (a phone keeps one: quality.ts).
      if (mesh.maxSh > hooks.maxShDegree) {
        mesh.maxSh = hooks.maxShDegree;
        mesh.updateGenerator();
      }
      if (tile.offset) offsets.set(mesh, tile.offset);
      // Every tile of the scan reads its cell, whether or not it carries ids: its centre in
      // the scan's frame, the tile's offset added, as the eye is measured in.
      const box = mesh.getBoundingBox(true);
      const [cx, cy, cz] = tile.offset ?? [0, 0, 0];
      cells.add(
        mesh,
        box.isEmpty()
          ? [cx, cy, cz]
          : box
              .getCenter(new THREE.Vector3())
              .add(new THREE.Vector3(cx, cy, cz))
              .toArray(),
      );
      const raw = await gunzip(bytes).catch(() => undefined);
      // Reading and digesting every centre is main-thread work: within the frame's budget.
      const read = raw
        ? await hooks.work
            .run(() => {
              const local = spzPickDataOf(raw);
              if (!local) return undefined;
              // The scan's frame: what `instances.json` and `skin.json` key a tile by.
              const data = {
                ...local,
                positions: siteFramePositions(local.positions, tile.offset),
              };
              return { data, checksum: checksumPositions(data.positions) };
            })
            .catch((error: unknown) => {
              cells.delete(mesh);
              mesh.dispose();
              throw error;
            })
        : undefined;
      if (read) {
        const { data, checksum } = read;
        const count = data.positions.length / 3;
        const binding: SparkTile = {
          checksum,
          count,
          pick: { checksum, count, ...data },
          doc: null,
          matched: false,
          ids: null,
          idSet: new Set(),
          skinDoc: null,
          skins: null,
          weights: null,
          weights2: null,
          skinSet: new Set(),
          modified: false,
          placement: null,
          placedPick: null,
        };
        tiles.set(mesh, binding);
        if (style || motion) bind(mesh, binding);
      }
      if (cells.drawing) bind(mesh, tiles.get(mesh));
      return mesh;
    },
    add: (mesh) => {
      scene.add(mesh);
      shown.add(mesh);
    },
    remove: (mesh) => {
      scene.remove(mesh);
      shown.delete(mesh);
    },
    dispose: (mesh) => {
      shown.delete(mesh);
      const layer = layers.get(mesh);
      if (layer) {
        layers.delete(mesh);
        releaseCones(layer.look.cones);
      }
      const tile = tiles.get(mesh);
      tile?.ids?.dispose();
      tile?.skins?.dispose();
      tile?.weights?.dispose();
      tile?.weights2?.dispose();
      tiles.delete(mesh);
      cells.delete(mesh);
      cellLevels.delete(mesh);
      modifiedAs.delete(mesh);
      mesh.dispose();
    },
    place: (mesh, matrix) => {
      const tile = tiles.get(mesh);
      const offset = offsets.get(mesh) ?? [0, 0, 0];
      if (matrix === null) {
        if (tile) {
          tile.placement = null;
          tile.placedPick = null;
        }
        mesh.position.set(...offset);
        mesh.quaternion.identity();
        return;
      }
      placement.fromArray(Array.from(matrix));
      // Only the matrix is kept: a pick moves the tile's splats there when it asks.
      if (tile) {
        (tile.placement ??= new THREE.Matrix4()).copy(placement);
        tile.placedPick = null;
      }
      // `matrix` moves the scan's frame; the mesh holds the tile's own, `offset` inside it.
      placement.multiply(shiftBy.makeTranslation(...offset));
      placement.decompose(mesh.position, mesh.quaternion, placedScale);
    },
    setInstances,
    pickTiles: () => {
      const out: PickTile[] = [];
      for (const mesh of shown) {
        const tile = tiles.get(mesh);
        if (!tile) continue;
        if (tile.placement) {
          tile.placedPick ??= placedPickTile(tile.pick, tile.placement);
          out.push(tile.placedPick);
        } else {
          out.push(tile.pick);
        }
      }
      return out;
    },
    // Spark generates into `current` and draws `display` until the sort of `current` lands
    // (asynchronously, at most every `minSortIntervalMs`): only then is the frame the state.
    settled: () =>
      !spark.sorting &&
      !spark.sortDirty &&
      spark.sortTimeoutId === undefined &&
      spark.display === spark.current,
    instanceTiles: () => {
      let matched = 0;
      for (const tile of tiles.values()) if (tile.matched) matched += 1;
      return { tiles: tiles.size, matched };
    },
    setMotion,
    motionTiles: () => {
      let skinned = 0;
      for (const tile of tiles.values()) if (tile.skins !== null) skinned += 1;
      return { skinned, redrawn };
    },
    // Spark shows a new mesh once a sort that includes it has run: until then the displayed
    // mapping holds none of its splats.
    isDrawn: (mesh) =>
      spark.display.mapping.some(
        (entry) => (entry.node === mesh || entry.node.parent === mesh) && entry.count > 0,
      ),
    fade: (mesh, alpha) => {
      mesh.opacity = alpha;
    },
    // What is drawn is what the streamer shows; its budget is the draw budget.
    setBudget: () => undefined,
    render: (pose: ScanPose) => {
      if (
        pose.width !== size.width ||
        pose.height !== size.height ||
        pose.pixelRatio !== size.pixelRatio
      ) {
        size = { width: pose.width, height: pose.height, pixelRatio: pose.pixelRatio };
        renderer.setPixelRatio(pose.pixelRatio);
        renderer.setSize(pose.width, pose.height, false);
      }
      camera.position.set(...pose.eye);
      camera.up.set(...pose.up);
      camera.lookAt(target.copy(camera.position).add(direction.set(...pose.direction)));
      camera.fov = THREE.MathUtils.radToDeg(pose.fovy);
      camera.aspect = pose.width / Math.max(1, pose.height);
      camera.near = pose.near;
      camera.far = pose.far;
      camera.updateProjectionMatrix();
      // A layer's fade follows the eye: its tiles are generated again (and sorted) once the
      // eye has moved enough to show (layerLook.ts `eyeMoved`).
      lastPoseEye = pose.eye;
      for (const [mesh, layer] of layers) {
        if (!layer.look.cones) continue;
        const eye = layerEye(layer.look, pose.eye);
        if (!eyeMoved(layer.lastEye, eye, layer.centre)) continue;
        layer.lastEye = eye;
        layer.uniforms.eye.value.fromArray(coneEye(layer.look, pose.eye));
        mesh.updateVersion();
      }
      // A tile whose cell level stepped is generated again (cellModifier.ts).
      cells.update(pose, (mesh, uniforms) => {
        writeLevel(mesh, uniforms);
        mesh.updateVersion();
      });
      drawing = true;
      try {
        renderer.render(scene, camera);
      } finally {
        drawing = false;
      }
    },
    destroy: () => {
      for (const off of cellLinks) off();
      if (cellGrid.value !== emptyCellGrid) cellGrid.value.dispose();
      emptyCellGrid.dispose();
      for (const tile of tiles.values()) {
        tile.ids?.dispose();
        tile.skins?.dispose();
        tile.weights?.dispose();
        tile.weights2?.dispose();
      }
      tiles.clear();
      layers.clear();
      for (const texture of coneTextures.values()) texture.dispose();
      coneTextures.clear();
      emptyCones.dispose();
      stateTexture?.dispose();
      for (const uniform of [handles, slots, poses]) uniform.value.dispose();
      emptyUint.dispose();
      emptyFloat.dispose();
      emptySplats.dispose();
      renderer.setAnimationLoop(null);
      // Spark's own: its accumulators' targets and textures, and its sort worker -- never
      // let go before, so each session left a worker running.
      scene.remove(spark);
      spark.dispose();
      renderer.dispose();
      // three's dispose frees what three made but keeps the context; losing it frees the
      // rest now rather than when the browser collects the canvas.
      renderer.forceContextLoss();
    },
  };
  // The scan's Confidence / Data age view, drawn as the view says (scanCellView.ts).
  const assetId = hooks.assetId;
  const cellLinks =
    assetId !== undefined
      ? [
          watchScanCellView(assetId, setCellView),
          reportScanCellView(assetId, () => cells.reading("spark", cellSample)),
        ]
      : [];
  return Promise.resolve(backend);
}
