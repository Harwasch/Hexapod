/**
 * The Spark back-end (cesium/scanView/sparkBackend.ts) as the overlay drives it: when Spark's
 * `onDirty` asks for a frame. WebGL is not in jsdom, so three's renderer is one that tells the
 * scene's objects they are drawn, and Spark's `SparkRenderer` is its frame-and-sort contract
 * (2.2, `spark.module.js`), nothing else:
 *
 * - a frame regenerates the splats (`onBeforeRender` -> `updateInternal`) when the camera is
 *   away from where the latest sort was taken from, and says so (`setDirty` -> `onDirty`,
 *   unless already dirty); the frame clears `dirty` as it ends;
 * - one sort runs at a time, of the latest generation, and says so when it lands; a
 *   generation made while one runs is sorted once it has.
 */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import type { SplatMesh } from "@sparkjsdev/spark";
import * as THREE from "three";
import { afterEach, describe, expect, it, vi } from "vitest";

import { OverlayFrames, type FrameClock } from "@/cesium/scanView/overlayFrames";
import { layerCones } from "@/cesium/scanView/layerLook";
import { createBackend } from "@/cesium/scanView/sparkBackend";
import { TileWork } from "@/cesium/scanView/tileWork";
import type { ScanBackend, ScanPose } from "@/cesium/scanView/types";
import { gunzip, spzPickDataOf } from "@/lib/spzPositions";
import { cellCount, type ViewConesMeta } from "@/lib/viewCones";
import { spzFromGlb } from "@/view/glb";
import { loadSplatTile } from "@/view/sparkStream";

/** What a test reads and does of the fake `SparkRenderer`. */
interface FakeSpark {
  /** Regenerations: frames whose camera was away from the latest sort's. */
  generated: number;
  sorting: boolean;
  /** The sort in flight lands. */
  land(): void;
}

const sparks = vi.hoisted(() => [] as FakeSpark[]);

vi.mock("three", async (importOriginal) => {
  const actual = await importOriginal<typeof THREE>();
  const nothing = (): void => undefined;
  class WebGLRenderer {
    readonly info = { render: { frame: 0 } };
    readonly setClearColor = nothing;
    readonly setPixelRatio = nothing;
    readonly setSize = nothing;
    readonly setAnimationLoop = nothing;
    readonly dispose = nothing;
    readonly forceContextLoss = nothing;
    /** As three's: the world matrices, then each object told it is about to be drawn. */
    render(scene: THREE.Scene, camera: THREE.Camera): void {
      this.info.render.frame += 1;
      scene.updateMatrixWorld();
      camera.updateMatrixWorld();
      scene.traverse((object) => {
        (object as { onBeforeRender: (...args: unknown[]) => void }).onBeforeRender(
          this,
          scene,
          camera,
        );
      });
    }
  }
  return { ...actual, WebGLRenderer };
});

vi.mock("@sparkjsdev/spark", async () => {
  const three = await vi.importActual<typeof THREE>("three");
  class SparkRenderer extends three.Object3D implements FakeSpark {
    generated = 0;
    sorting = false;
    sortDirty = false;
    sortTimeoutId: ReturnType<typeof setTimeout> | undefined = undefined;
    // Spark draws `display` and generates into `current`: the same here, one mapping.
    readonly display = {};
    readonly current = this.display;
    private dirty = true;
    private readonly sortedCenter = new three.Vector3().setScalar(Number.NEGATIVE_INFINITY);
    private readonly generatedAt = new three.Vector3();
    private readonly onDirty: (() => void) | undefined;
    private landing: (() => void) | null = null;

    constructor(options: { onDirty?: () => void }) {
      super();
      this.onDirty = options.onDirty;
      sparks.push(this);
    }

    override onBeforeRender(
      _renderer: THREE.WebGLRenderer,
      _scene: THREE.Scene,
      camera: THREE.Camera,
    ): void {
      const center = camera.getWorldPosition(new three.Vector3());
      if (center.distanceTo(this.sortedCenter) > 1e-3) {
        this.generated += 1;
        this.generatedAt.copy(center);
        this.sortDirty = true;
        this.setDirty();
      }
      this.driveSort();
      this.dirty = false;
    }

    land(): void {
      const landing = this.landing;
      this.landing = null;
      landing?.();
    }

    override dispose(): void {
      this.landing = null;
    }

    private setDirty(): void {
      if (!this.dirty) {
        this.dirty = true;
        this.onDirty?.();
      }
    }

    private driveSort(): void {
      if (this.sorting || !this.sortDirty) return;
      this.sorting = true;
      this.sortDirty = false;
      this.sortedCenter.copy(this.generatedAt);
      this.landing = () => {
        this.sorting = false;
        this.setDirty();
        this.driveSort();
      };
    }
  }
  const uniform = (value: unknown) => ({ value });
  return {
    SparkRenderer,
    dyno: {
      dynoSampler2D: uniform,
      dynoUsampler2D: uniform,
      dynoVec4: uniform,
      dynoMat4: uniform,
      // A layer's modifier is built and handed to the mesh, never run here.
      dynoBlock: () => ({}),
      Gsplat: {},
    },
  };
});

// Tiles are not loaded here; Spark's own tile loading stays out of the module graph.
vi.mock("@/view/sparkStream", () => ({ loadSplatTile: vi.fn() }));

function poseAt(eye: [number, number, number]): ScanPose {
  return {
    eye,
    direction: [0, 1, 0],
    up: [0, 0, 1],
    fovy: 1,
    near: 0.1,
    far: 1000,
    width: 960,
    height: 600,
    pixelRatio: 1,
  };
}

/**
 * The overlay's frames (overlayFrames.ts) drawing the Spark back-end, with `frameWanted` as
 * the host wires it; `display(n)` is n display frames.
 */
async function rig() {
  let now = 0;
  let callbacks: (() => void)[] = [];
  const clock: FrameClock = {
    now: () => now,
    requestFrame: (callback) => {
      callbacks.push(callback);
      return callbacks.length;
    },
    cancelFrame: () => {
      callbacks = [];
    },
    setTimer: () => 0,
    clearTimer: () => undefined,
  };
  const state = { pose: poseAt([0, -40, 10]), renders: 0 };
  let backend: ScanBackend<SplatMesh> | null = null;
  const driver = new OverlayFrames(
    () => () => undefined,
    {
      changed: () => false,
      draw: () => {
        backend?.render(state.pose);
        state.renders += 1;
        return { again: false, by: null };
      },
    },
    clock,
  );
  backend = await createBackend(document.createElement("canvas"), 3_000_000, {
    frameWanted: () => driver.wake("renderer"),
    work: new TileWork(),
    maxShDegree: 3,
  });
  const spark = sparks.at(-1);
  if (!spark) throw new Error("no SparkRenderer made");
  const display = (frames: number): void => {
    for (let i = 0; i < frames; i++) {
      now += 16;
      const due = callbacks;
      callbacks = [];
      for (const callback of due) callback();
    }
  };
  return { state, driver, backend, spark, display };
}

describe("the Spark back-end asking for frames", () => {
  afterEach(() => {
    sparks.length = 0;
  });

  it("a still view after a move draws nothing more while an earlier view's sort is in flight", async () => {
    const { state, driver, backend, spark, display } = await rig();
    // The first frame: generated, and its sort runs.
    driver.wake("start");
    display(1);
    expect(state.renders).toBe(1);
    expect(spark.sorting).toBe(true);

    // The camera moves on and stops (the globe's frame draws it) before that sort lands. The
    // frame regenerates -- the camera is away from where the sort was taken -- and Spark says
    // so from inside it. Asked for, the next frame did the same, and the next: a frame every
    // display frame of a still view, for as long as the sort took (seconds on a software GPU,
    // CI's `scanOverlayIdle` "spark draws nothing once a still scan has loaded").
    state.pose = poseAt([2, -40, 10]);
    driver.wake("camera");
    display(1);
    expect(state.renders).toBe(2);
    expect(spark.generated).toBe(2);
    display(120);
    expect(state.renders).toBe(2);
    expect(spark.generated).toBe(2);
    expect(backend.settled?.()).toBe(false);

    // The sort lands: one frame shows it, and the sort of the view that rests begins.
    spark.land();
    display(120);
    expect(state.renders).toBe(3);
    expect(spark.sorting).toBe(true);
    // That one lands: one frame more, and nothing after it.
    spark.land();
    display(120);
    expect(state.renders).toBe(4);
    expect(spark.generated).toBe(2);
    expect(backend.settled?.()).toBe(true);
    spark.land();
    display(600);
    expect(state.renders).toBe(4);
    backend.destroy();
  });

  it("a sort landing between frames asks for the frame that shows it", async () => {
    const { state, driver, backend, spark, display } = await rig();
    driver.wake("start");
    display(1);
    const before = state.renders;
    display(30);
    expect(state.renders).toBe(before);
    spark.land();
    display(1);
    expect(state.renders).toBe(before + 1);
    backend.destroy();
  });
});

describe("the Spark back-end and tile frames", () => {
  afterEach(() => {
    sparks.length = 0;
  });

  it("a tile's checksum and pick are site-frame and place(null) restores its offset", async () => {
    // A far tile of the committed 10.4 km site: written 2.6 km east and 1.5 km north of the
    // scan's origin, in a frame of its own (data/tiles/synthetic-far).
    const far = resolve(process.cwd(), "../../data/tiles/synthetic-far");
    const uri = "splat_4-4-2.glb";
    const expected = (
      JSON.parse(readFileSync(resolve(far, "source/expected.json"), "utf8")) as {
        tiles: Record<string, { offset: [number, number, number]; checksum: string }>;
      }
    ).tiles[uri];
    if (!expected) throw new Error("the fixture has no such tile");
    const offset = expected.offset;
    const glb = readFileSync(resolve(far, "splat", uri));
    const bytes = spzFromGlb(glb.buffer.slice(glb.byteOffset, glb.byteOffset + glb.byteLength));
    // As sparkStream's does: the mesh comes back at the tile's offset.
    const mesh = Object.assign(new THREE.Object3D(), {
      maxSh: 0,
      updateGenerator: vi.fn(),
      dispose: vi.fn(),
      // Every scan tile reads its cell (the cell view), centred by its box.
      getBoundingBox: () => new THREE.Box3(),
    });
    mesh.position.set(...offset);
    vi.mocked(loadSplatTile).mockResolvedValue({ mesh: mesh as unknown as SplatMesh, bytes });

    const { backend } = await rig();
    const tile = { uri, gaussians: 950, geometricError: 0, children: [], offset };
    const loaded = await backend.load("https://tiles.example/far/tileset.json", tile);
    backend.add(loaded);
    const [pick] = backend.pickTiles?.() ?? [];
    expect(pick?.checksum).toBe(expected.checksum);
    // Every centre is in the scan's frame, where the plot is: within metres of (2600, 1800).
    let northMost = Number.NEGATIVE_INFINITY;
    for (let i = 0; i < (pick?.count ?? 0); i++) {
      northMost = Math.max(northMost, pick?.positions[i * 3 + 1] ?? Number.NEGATIVE_INFINITY);
    }
    expect(northMost).toBeGreaterThan(1795);
    expect(northMost).toBeLessThan(1805);

    // A placement moves the scan's frame: the tile's own sits `offset` inside it, so the mesh
    // goes to M · T(offset). A turn tells that from T(offset) · M, which a pure lift cannot.
    const turn = new THREE.Matrix4().makeRotationZ(Math.PI / 2).setPosition(10, 20, 30);
    backend.place?.(loaded, turn.toArray());
    const want = new THREE.Vector3(...offset).applyMatrix4(turn).toArray();
    mesh.position.toArray().forEach((v, i) => expect(v).toBeCloseTo(want[i] ?? Number.NaN, 9));
    const turned = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 0, 1), Math.PI / 2);
    expect(mesh.quaternion.angleTo(turned)).toBeLessThan(1e-9);
    backend.place?.(loaded, null);
    expect(mesh.position.toArray()).toEqual(offset);
    expect(mesh.quaternion.toArray()).toEqual([0, 0, 0, 1]);
    backend.destroy();
  });

  it("a layer's far tile is faded from its own place, and place(null) puts it back there", async () => {
    const far = resolve(process.cwd(), "../../data/tiles/synthetic-far");
    const uri = "splat_4-4-2.glb";
    const offset = (
      JSON.parse(readFileSync(resolve(far, "source/expected.json"), "utf8")) as {
        tiles: Record<string, { offset: [number, number, number] }>;
      }
    ).tiles[uri]?.offset;
    if (!offset) throw new Error("the fixture has no such tile");
    const glb = readFileSync(resolve(far, "splat", uri));
    const bytes = spzFromGlb(glb.buffer.slice(glb.byteOffset, glb.byteOffset + glb.byteLength));
    const local = spzPickDataOf(await gunzip(bytes))?.positions;
    if (!local) throw new Error("no positions");
    // As Spark's: the box of the tile's own (local) centres, the mesh at its offset.
    const box = new THREE.Box3().setFromArray(local);
    const updateVersion = vi.fn();
    const mesh = Object.assign(new THREE.Object3D(), {
      maxSh: 0,
      updateGenerator: vi.fn(),
      updateVersion,
      dispose: vi.fn(),
      worldModifier: undefined,
      getBoundingBox: () => box.clone(),
    });
    mesh.position.set(...offset);
    vi.mocked(loadSplatTile).mockResolvedValue({ mesh: mesh as unknown as SplatMesh, bytes });

    const { backend } = await rig();
    const tile = { uri, gaussians: 552, geometricError: 0, children: [], offset };
    const layer = await backend.loadLayer?.("https://tiles.example/far/tileset.json", tile);
    if (!layer) throw new Error("no layer loaded");
    const meta: ViewConesMeta = {
      format: "hexapod.viewcones",
      version: 1,
      uri: "viewcones.bin",
      origin: [2500, 700, -10],
      cell: 50,
      dims: [2, 12, 1],
      fadeDeg: 20,
    };
    const look = {
      highlight: false,
      cones: layerCones(meta, new Uint8Array(cellCount(meta) * 4)),
      fromScan: new THREE.Matrix4().toArray(),
    };
    backend.setLayerLook?.(layer, look);
    // Ten metres above the tile where it is drawn (the scan's frame), then a metre over: a
    // tenth of the way there is enough to fade again (layerLook.ts `eyeMoved`). Measured from
    // the tile's local box instead, 3 km off, it would need thirty metres.
    const centre = box.getCenter(new THREE.Vector3()).add(new THREE.Vector3(...offset));
    backend.render(poseAt([centre.x, centre.y, centre.z + 10]));
    const faded = updateVersion.mock.calls.length;
    backend.render(poseAt([centre.x + 1, centre.y, centre.z + 10]));
    expect(updateVersion.mock.calls.length).toBe(faded + 1);

    backend.place?.(layer, new THREE.Matrix4().makeTranslation(5, 0, 0).toArray());
    backend.place?.(layer, null);
    expect(mesh.position.toArray()).toEqual(offset);
    backend.destroy();
  });

  it("a placed layer's fade is measured in the layer's frame, eye and tile alike", async () => {
    const far = resolve(process.cwd(), "../../data/tiles/synthetic-far");
    const uri = "splat_4-4-2.glb";
    const offset = (
      JSON.parse(readFileSync(resolve(far, "source/expected.json"), "utf8")) as {
        tiles: Record<string, { offset: [number, number, number] }>;
      }
    ).tiles[uri]?.offset;
    if (!offset) throw new Error("the fixture has no such tile");
    const glb = readFileSync(resolve(far, "splat", uri));
    const bytes = spzFromGlb(glb.buffer.slice(glb.byteOffset, glb.byteOffset + glb.byteLength));
    const local = spzPickDataOf(await gunzip(bytes))?.positions;
    if (!local) throw new Error("no positions");
    const box = new THREE.Box3().setFromArray(local);
    const updateVersion = vi.fn();
    const mesh = Object.assign(new THREE.Object3D(), {
      maxSh: 0,
      updateGenerator: vi.fn(),
      updateVersion,
      dispose: vi.fn(),
      worldModifier: undefined,
      getBoundingBox: () => box.clone(),
    });
    mesh.position.set(...offset);
    vi.mocked(loadSplatTile).mockResolvedValue({ mesh: mesh as unknown as SplatMesh, bytes });

    const { backend } = await rig();
    const tile = { uri, gaussians: 552, geometricError: 0, children: [], offset };
    const layer = await backend.loadLayer?.("https://tiles.example/far/tileset.json", tile);
    if (!layer) throw new Error("no layer loaded");
    const meta: ViewConesMeta = {
      format: "hexapod.viewcones",
      version: 1,
      uri: "viewcones.bin",
      origin: [2500, 700, -10],
      cell: 50,
      dims: [2, 12, 1],
      fadeDeg: 20,
    };
    // The layer's frame turned a quarter and 3 km off the scan's (scanLayers.ts: `fromScan`
    // is the inverse of the placement the layer's tiles are drawn at).
    const placement = new THREE.Matrix4().makeRotationZ(Math.PI / 2).setPosition(-3000, 500, 0);
    const look = {
      highlight: false,
      cones: layerCones(meta, new Uint8Array(cellCount(meta) * 4)),
      fromScan: placement.clone().invert().toArray(),
    };
    backend.place?.(layer, placement.toArray());
    backend.setLayerLook?.(layer, look);
    const own = box.getCenter(new THREE.Vector3()).add(new THREE.Vector3(...offset));
    // Ten metres above the tile where it is drawn, then a metre over: it fades again.
    const drawn = own.clone().applyMatrix4(placement);
    backend.render(poseAt([drawn.x, drawn.y, drawn.z + 10]));
    let faded = updateVersion.mock.calls.length;
    backend.render(poseAt([drawn.x + 1, drawn.y, drawn.z + 10]));
    expect(updateVersion.mock.calls.length).toBe(faded + 1);
    // Above where the tile's own coordinates would be in the scan's frame, kilometres from
    // where it is drawn: a metre is far under a hundredth of the way, so no fade.
    backend.render(poseAt([own.x, own.y, own.z + 10]));
    faded = updateVersion.mock.calls.length;
    backend.render(poseAt([own.x + 1, own.y, own.z + 10]));
    expect(updateVersion.mock.calls.length).toBe(faded);
    backend.destroy();
  });
});
