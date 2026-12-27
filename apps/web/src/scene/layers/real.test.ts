import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { PerspectiveCamera, type Group, type WebGLRenderer } from "three";
import { decode, encode } from "@twin/live";
import { memory, type Element, type Snapshot } from "../store";
import type { Layer } from "./layer";
import { real } from "./real";
import { glb } from "./glbFixture";
import { lodRows, plan } from "./meshLod";

/** A T2KF keyframe with unknown depth and `size` bytes of "JPEG" (sizes stand for resolution). */
function keyframe(size: number, k = [0.5, 0.5, 0.5, 0.5]) {
  const head = new ArrayBuffer(24 + 2 * 4 * 3);
  const view = new DataView(head);
  view.setUint32(0, 0x54324b46);
  view.setUint16(4, 4, true);
  view.setUint16(6, 3, true);
  k.forEach((v, i) => view.setFloat32(8 + 4 * i, v, true));
  const out = new Uint8Array(head.byteLength + size);
  out.set(new Uint8Array(head));
  return out.buffer;
}
/** A 1 × 1 m wall at z = -2 facing +Z. */
const wall = () =>
  encode({
    kind: "add",
    anchor: 1,
    color: 0,
    ms: 1,
    values: [-0.5, -0.5, -2, 0.5, -0.5, -2, 0.5, 0.5, -2, -0.5, 0.5, -2],
    indices: [0, 1, 2, 0, 2, 3],
  }).slice().buffer;

beforeEach(() => {
  // Full frames are 640 px wide, thumbnails 160 px.
  vi.stubGlobal(
    "createImageBitmap",
    vi.fn((source: Blob | { width: number; height: number }) =>
      Promise.resolve(
        source instanceof Blob
          ? source.size > 1000
            ? { width: 640, height: 480, close: vi.fn() }
            : { width: 160, height: 120, close: vi.fn() }
          : { width: 160, height: 120, close: vi.fn() },
      ),
    ),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
});

function fixture(photos: { version: number; pose: number[]; k?: number[]; hang?: boolean }[]) {
  const state = memory();
  const canvas = document.createElement("canvas");
  const calls: string[] = [];
  const preview = vi.fn((version: number, _signal: AbortSignal, max?: number) => {
    calls.push(String(version) + (max ? "@" + String(max) : ""));
    if (version === 100) return Promise.resolve(wall());
    const p = photos.find((q) => q.version === version);
    if (!p || p.hang) return new Promise<ArrayBuffer>(() => undefined);
    // Photos arrive after the mesh, as on a slow link.
    return new Promise<ArrayBuffer>((done) =>
      setTimeout(() => done(keyframe(max ? 100 : 5000, p.k)), 20),
    );
  });
  const context = {
    state,
    preview,
    invalidate: vi.fn(),
    read: vi.fn(),
    camera: new PerspectiveCamera(),
    renderer: {
      domElement: canvas,
      capabilities: { getMaxAnisotropy: () => 1 },
    } as unknown as WebGLRenderer,
    lod: Promise.resolve({ version: 0, mesh: [], photoMax: 160 }),
  };
  let version = 0;
  const push = (element: Partial<Element> & Pick<Element, "id" | "layer" | "class">) => {
    // Include intervening scene revisions so the head agrees with the build version.
    while (element.version && version + 1 < element.version) {
      version++;
      state.apply({ version, op: "version", ms: version });
    }
    version++;
    state.apply({
      version,
      op: "upsert",
      ms: version,
      element: {
        version: element.version ?? version,
        pose: [0, 0, 0, 0, 0, 0, 1],
        bounds: [],
        createdAt: new Date(version).toISOString(),
        supersededAt: null,
        provenance: "observed",
        evidenceRefs: [],
        ...element,
      },
    });
  };
  for (const p of photos)
    push({ id: "kf:a:" + String(p.version), layer: "photo", class: "keyframe", ...p });
  push({ id: "mesh:a:1", layer: "mesh", class: "chunk", version: 100 });
  return { context, calls, push, stats: canvas.dataset };
}
const settle = (layer: Layer, check: () => void) =>
  vi.waitFor(() => {
    layer.frame?.(Infinity);
    check();
  });

test("the live mesh shows the photo that sees it, and reads that photo's full frame at once", async () => {
  const { context, calls, stats } = fixture([{ version: 1, pose: [0, 0, 0, 0, 0, 0, 1] }]);
  // Frames run only when the layer asks for one, as on the stage.
  const holder: { layer?: Layer } = {};
  context.invalidate.mockImplementation(() => setTimeout(() => holder.layer?.frame?.(Infinity)));
  const layer = real(context);
  holder.layer = layer;
  layer.frame?.(Infinity);
  await vi.waitFor(() => expect(stats.realTextured).toBe("1"));
  expect(calls).toContain("1@160");
  await vi.waitFor(() => expect(stats.realFull).toBe("1"));
  expect(calls).toContain("1");
  expect(stats.photoLevel).toBe("coarse");
  // Never a splat: the Real layer reads no tile.
  void layer.dispose?.();
});

test("full frames near the camera load first and never wait behind missing thumbnails", async () => {
  const narrow = [1.5, 1.5, 0.5, 0.5];
  const { context, calls, stats } = fixture([
    { version: 1, pose: [-0.3, 0, -1, 0, 0, 0, 1], k: narrow },
    { version: 2, pose: [0.3, 0, -1, 0, 0, 0, 1], k: narrow },
    // A photo still loading (a scan keeps sending new ones).
    { version: 3, pose: [0, 0, 5, 0, 0, 0, 1], hang: true },
  ]);
  context.camera.position.set(0.4, 0, 0);
  const layer = real(context);
  await settle(layer, () => expect(stats.realTextured).toBe("1"));
  await settle(layer, () => expect(calls.filter((c) => !c.includes("@"))).toContain("1"));
  const full = calls.filter((c) => c === "1" || c === "2");
  expect(full[0]).toBe("2");
  expect(calls).toContain("3@160");
  void layer.dispose?.();
});

test("after the build the coarse mesh replaces the live one, then finer tiles, never a blank frame", async () => {
  const { context, push, stats } = fixture([{ version: 1, pose: [0, 0, 0, 0, 0, 0, 1] }]);
  const reads = new Map<string, () => void>();
  const tri = glb([-0.5, -0.5, -2, 0.5, -0.5, -2, 0.5, 0.5, -2], [0, 1, 2]);
  const bytes = vi.fn(
    (path: string) => new Promise<ArrayBuffer>((done) => reads.set(path, () => done(tri))),
  );
  const layer = real({ ...context, bytes });
  const built = () => layer.group.getObjectByName("mesh-lod") as Group;
  const shown = () =>
    built()
      .children.filter((c) => c.visible)
      .map((c) => c.name);
  const live = () => (layer.group.userData.mesh as Group).visible;
  await settle(layer, () => expect(stats.realTextured).toBe("1"));
  const lod = (n: number, tile: string, bounds: number[]) =>
    push({
      id: "mesh-lod:b:" + tile,
      version: 101 + n,
      layer: "real",
      class: "mesh-lod",
      bounds,
      ...({ lod: n, url: "/builds/b/" + tile + ".glb" } as object),
    });
  // The first phone stays connected throughout the build.
  layer.packet?.("a", decode(new Uint8Array(wall())), 0);
  lod(0, "0", [-1, -1, -3, 1, 1, -1]);
  lod(1, "1a", [-1, -1, -3, 0, 1, -1]);
  lod(1, "1b", [0, -1, -3, 1, 1, -1]);
  const frames: boolean[] = [];
  const frame = () => {
    layer.frame?.(Infinity);
    frames.push(live() || shown().length > 0);
  };
  frame();
  // The coarse level is read first and the live textured mesh stays until it draws.
  expect(bytes.mock.calls[0]?.[0]).toBe("/builds/b/0.glb");
  expect(live()).toBe(true);
  reads.get("/builds/b/0.glb")?.();
  await vi.waitFor(() => {
    frame();
    expect(shown()).toEqual(["lod:0"]);
  });
  const drawBuilt = () =>
    built().traverseVisible((node) =>
      node.onAfterRender(...([] as unknown as Parameters<typeof node.onAfterRender>)),
    );
  expect(live()).toBe(true);
  drawBuilt();
  frame();
  expect(live()).toBe(false);
  expect(stats.realLive).toBe("false");
  await vi.waitFor(() => {
    frame();
    expect(reads.size).toBe(3);
  });
  reads.get("/builds/b/1a.glb")?.();
  await vi.waitFor(() => {
    frame();
    expect(shown().sort()).toEqual(["lod:0", "lod:1"]);
  });
  reads.get("/builds/b/1b.glb")?.();
  await vi.waitFor(() => {
    frame();
    expect(shown().sort()).toEqual(["lod:0", "lod:1", "lod:1"]);
  });
  drawBuilt();
  frame();
  expect(shown()).toEqual(["lod:1", "lod:1"]);
  expect(live()).toBe(false);
  expect(frames.every(Boolean)).toBe(true);
  // Revisit: a prior build remains under the new scan.
  layer.packet?.(
    "next",
    {
      kind: "add",
      anchor: 1,
      color: 0,
      ms: 1,
      values: [0, 0, 0, 1, 0, 0, 0, 1, 0],
      indices: [0, 1, 2],
    },
    0,
  );
  frame();
  expect(live()).toBe(true);
  expect(shown()).toEqual(["lod:1", "lod:1"]);
  // A parked phone can remain in the room after Stop.
  context.state.store.setState({
    scans: [{ sensorId: "next", stoppedAt: new Date().toISOString() }] as NonNullable<
      Snapshot["scans"]
    >,
  });
  frame();
  expect(live()).toBe(false);
  push({ id: "mesh:next:1", layer: "mesh", class: "chunk", version: 103 });
  layer.leave?.("next");
  frame();
  expect(live()).toBe(true);
  void layer.dispose?.();
});

test("mesh-lod rows: tolerant fields, coarse first, nearest first within a level", () => {
  const row = (id: string, extra: object, bounds = [0, 0, 0, 1, 1, 1]) =>
    ({
      id,
      version: 1,
      layer: "real",
      class: "mesh-lod",
      bounds,
      evidenceRefs: [],
      ...extra,
    }) as unknown as Element;
  const rows = lodRows([
    row("a", { lod: 1, url: "/far.glb" }, [9, 0, 0, 10, 1, 1]),
    row("b", { lod: 1, url: "/near.glb" }),
    row("c", { attrs: { lod: 0, url: "/coarse.glb" } }),
    row("x:lod:2", { evidenceRefs: ["https://cdn/x.glb"] }),
    row("bad", { lod: 1 }),
  ]);
  expect(rows.map((r) => r.url)).toEqual([
    "/far.glb",
    "/near.glb",
    "/coarse.glb",
    "https://cdn/x.glb",
  ]);
  const eye = rows[1]!.centre.clone();
  const first = plan(rows, new Set(), eye);
  expect(first.next.map((r) => r.url)).toEqual([
    "/coarse.glb",
    "/near.glb",
    "/far.glb",
    "https://cdn/x.glb",
  ]);
  expect(first.liveHidden).toBe(false);
  const coarse = plan(rows, new Set([rows[2]!.key]), eye);
  expect(coarse.liveHidden).toBe(true);
  expect([...coarse.visible]).toEqual([0]);
  const level1 = plan(rows, new Set([rows[2]!.key, rows[0]!.key, rows[1]!.key]), eye);
  expect([...level1.visible]).toEqual([1]);
});

test("a full projection draws before the thumbnail binding is retired", async () => {
  const { context, stats } = fixture([{ version: 1, pose: [0, 0, 0, 0, 0, 0, 1] }]);
  const layer = real(context);
  await settle(layer, () => expect(stats.realTextured).toBe("1"));
  const cell = (layer.group.userData.mesh as Group).children[0]!;
  const surface = cell.children[0]!;
  const draw = (node: typeof surface) =>
    node.onAfterRender(...([] as unknown as Parameters<typeof node.onAfterRender>));
  draw(surface);
  await settle(layer, () => expect(stats.realFull).toBe("1"));
  expect(cell.children).toHaveLength(2);
  const sharper = cell.children[1]!;
  draw(sharper);
  layer.frame?.(Infinity);
  expect(cell.children).toHaveLength(1);
  expect(stats.photoLevel).toBe("full");
  void layer.dispose?.();
});

test("a revised photo cannot clear a drawn projection while its replacement is unavailable", async () => {
  const { context, stats, push, calls } = fixture([{ version: 1, pose: [0, 0, 0, 0, 0, 0, 1] }]);
  const layer = real(context);
  await settle(layer, () => expect(stats.realTextured).toBe("1"));
  const group = layer.group.userData.mesh as Group;
  group.traverseVisible((node) =>
    node.onAfterRender(...([] as unknown as Parameters<typeof node.onAfterRender>)),
  );
  push({ id: "kf:a:1", layer: "photo", class: "keyframe", version: 2 });
  layer.frame?.(Infinity);
  expect(calls).toContain("2@160");
  expect(stats.realTextured).toBe("1");
  void layer.dispose?.();
});

test("a different phone's build cannot retire the current scan", async () => {
  const { context, push, stats } = fixture([]);
  const tri = glb([-0.5, -0.5, -2, 0.5, -0.5, -2, 0.5, 0.5, -2], [0, 1, 2]);
  const layer = real({ ...context, bytes: () => Promise.resolve(tri) });
  layer.packet?.("a", decode(new Uint8Array(wall())), 0);
  const built = layer.group.getObjectByName("mesh-lod")!;
  for (const [index, sensor] of ["b", "a"].entries()) {
    push({
      id: "real:" + sensor + ":lod0",
      version: 101 + index,
      layer: "real",
      class: "mesh-lod",
      lod: 0,
      url: "/builds/" + sensor + ".glb",
    });
    await settle(layer, () => expect(built.children).toHaveLength(index + 1));
    expect(stats.realLive).toBe("true");
    built.traverseVisible((node) =>
      node.onAfterRender(...([] as unknown as Parameters<typeof node.onAfterRender>)),
    );
    layer.frame?.(Infinity);
    expect(stats.realLive).toBe(sensor === "a" ? "false" : "true");
  }
  void layer.dispose?.();
});
