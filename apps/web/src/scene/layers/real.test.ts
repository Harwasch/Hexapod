import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  PerspectiveCamera,
  type Group,
  type Mesh,
  type ShaderMaterial,
  type WebGLRenderer,
} from "three";
import { decode, encode } from "@twin/live";
import { memory, type Element } from "../store";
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
    if (state.at(Infinity).elements.some((e) => e.version === version && e.layer === "mesh"))
      return Promise.resolve(wall());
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
  push({ id: "mesh:a:1", layer: "mesh", class: "chunk" });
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
  expect(stats.photoLevel).toBe("full");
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
      layer: "real",
      class: "mesh-lod",
      bounds,
      ...({ lod: n, url: "/builds/b/" + tile + ".glb" } as object),
    });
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
    expect(shown()).toEqual(["lod:1", "lod:1"]);
  });
  expect(frames.every(Boolean)).toBe(true);
  void layer.dispose?.();
});

async function finishedBuild() {
  const { context, push, stats } = fixture([]);
  const tri = glb([-0.5, -0.5, -2, 0.5, -0.5, -2, 0.5, 0.5, -2], [0, 1, 2]);
  const layer = real({ ...context, bytes: () => Promise.resolve(tri) });
  const live = layer.group.userData.mesh as Group;
  await settle(layer, () => expect(live.children).toHaveLength(1));
  push({ id: "real:a:lod0", layer: "real", class: "mesh-lod", lod: 0, url: "/a.glb" });
  await settle(layer, () => expect(stats.realLod).toBe("0"));
  return { layer, live, push, stats, preview: context.preview };
}

test("a revisit draws only the new scan's textured wall alongside the finished build", async () => {
  const { layer, live, push, stats, preview } = await finishedBuild();
  push({ id: "mesh:b:1", layer: "mesh", class: "chunk", pose: [0.1, 0, 0, 0, 0, 0, 1] });
  layer.frame?.(Infinity);
  preview.mockResolvedValue(keyframe(100));
  push({ id: "kf:b:1", layer: "photo", class: "keyframe" });
  layer.frame?.(Infinity);
  expect(stats.realLive).toBe("true");
  await settle(layer, () => expect(stats.realTextured).toBe("1"));
  expect(live.children.map((node) => node.position.x)).toEqual([0.1]);
  const surface = live.children[0]?.children[0] as Mesh;
  expect((surface.material as ShaderMaterial).polygonOffsetFactor).toBeLessThan(0);
  expect(layer.group.getObjectByName("lod:0")?.visible).toBe(true);
  void layer.dispose?.();
});

test("a finished build hides its own older wall until that anchor is revised", async () => {
  const { layer, live, push, stats } = await finishedBuild();
  expect(live.visible).toBe(false);
  expect(stats.realLive).toBe("false");
  expect(layer.group.getObjectByName("lod:0")?.visible).toBe(true);
  push({ id: "mesh:a:1", layer: "mesh", class: "chunk", pose: [1, 0, 0, 0, 0, 0, 1] });
  await settle(layer, () => expect(live.children[0]?.position.x).toBe(1));
  expect(live.visible).toBe(true);
  void layer.dispose?.();
});

test("a room packet draws over the build before its stored revision arrives", async () => {
  const { layer, live, push } = await finishedBuild();
  layer.packet?.("b", decode(new Uint8Array(wall())), 0);
  layer.frame?.(Infinity);
  expect(live.visible).toBe(true);
  expect(live.children).toHaveLength(1);
  expect(layer.group.getObjectByName("lod:0")?.visible).toBe(true);
  layer.leave?.("b");
  push({ id: "real:b:lod0", layer: "real", class: "mesh-lod", lod: 0, url: "/b.glb" });
  await settle(layer, () => expect(live.visible).toBe(false));
  void layer.dispose?.();
});

test("a new photo can supply its own depth patch when only the built scan has chunks", async () => {
  const { layer, live, push, stats, preview } = await finishedBuild();
  const data = keyframe(100);
  new Uint16Array(data, 24, 12).fill(2000);
  preview.mockResolvedValue(data);
  push({ id: "kf:b:1", layer: "photo", class: "keyframe" });
  await settle(layer, () => expect(Number(stats.realTextured)).toBeGreaterThan(0));
  expect(live.visible).toBe(true);
  expect(stats.realLod).toBe("0");
  void layer.dispose?.();
});

test("a late build only replaces its own scan in a mixed whole-place bundle", async () => {
  const { context, push, stats } = fixture([]);
  push({ id: "mesh:b:1", layer: "mesh", class: "chunk", pose: [1, 0, 0, 0, 0, 0, 1] });
  const tri = glb([-0.5, -0.5, -2, 0.5, -0.5, -2, 0.5, 0.5, -2], [0, 1, 2]);
  const bytes = vi.fn((path: string) => Promise.resolve(path === "/bundle" ? wall() : tri));
  const layer = real({
    ...context,
    bytes,
    lod: Promise.resolve({ version: 2, mesh: [{ level: 0, triangles: 2, path: "/bundle" }] }),
  });
  const live = layer.group.userData.mesh as Group;
  await settle(layer, () => expect(live.getObjectByName("lod")).toBeDefined());
  push({
    id: "real:a:lod0",
    layer: "real",
    class: "mesh-lod",
    lod: 0,
    url: "/api/v1/scenes/place/previews/3",
  });
  await settle(layer, () => expect(stats.realLod).toBe("0"));
  await settle(layer, () => expect(live.children.map((node) => node.position.x)).toEqual([1]));
  expect(live.visible).toBe(true);
  expect(bytes.mock.calls.map(([path]) => path)).toEqual(["/bundle", "/previews/3"]);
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
