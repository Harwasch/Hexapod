import { expect, test, vi } from "vitest";
import {
  PerspectiveCamera,
  type LineBasicMaterial,
  type InterleavedBufferAttribute,
  type Mesh,
  type Material,
  type BufferGeometry,
  type WebGLRenderer,
  LineSegments,
  Vector3,
} from "three";
import type { Line2 } from "three/examples/jsm/lines/Line2.js";
import { encode, type Packet } from "@twin/live";
import { memory, type Element } from "../store";
import { reportMesh } from "../stage";
import { cameras, trail } from "./cameras";
import { FUSED, grey, mesh, meshWith } from "./mesh";
import { live } from "./live";

function fixture() {
  const state = memory();
  const preview = vi.fn(() =>
    Promise.resolve(
      encode({
        kind: "add",
        anchor: 1,
        color: 0,
        ms: 1,
        values: [0, 0, 0, 1, 0, 0, 0, 1, 0],
        indices: [0, 1, 2],
      }).slice().buffer,
    ),
  );
  const context = {
    state,
    preview,
    invalidate: vi.fn(),
    read: vi.fn(),
    camera: new PerspectiveCamera(),
    renderer: { domElement: document.createElement("canvas") } as WebGLRenderer,
  };
  const push = (version: number, id: string, layer = "photo") => {
    const element: Element = {
      id,
      version,
      pose: [version, 0, 0, 0, 0, 0, 1],
      class: layer === "photo" ? "keyframe" : "chunk",
      layer,
      bounds: [],
      createdAt: new Date(version).toISOString(),
      supersededAt: null,
      provenance: "observed",
      evidenceRefs: [],
    };
    state.apply({ version, op: "upsert", ms: version, element });
  };
  return { state, context, push };
}

test("the camera path is one glowing line per phone with a frustum at the current pose", () => {
  const { context, push } = fixture();
  const layer = cameras(context);
  push(1, "kf:a:0");
  push(2, "kf:b:0");
  push(3, "kf:a:1");
  push(4, "kf:a:2");
  layer.frame?.(4);
  expect(layer.group.userData.keyframes).toBe(4);
  const frustums = layer.group.children.filter((child) => child instanceof LineSegments);
  expect(frustums.map((f) => f.name).sort()).toEqual(["pose:a", "pose:b"]);
  for (const cone of frustums) {
    expect((cone.material as LineBasicMaterial).color.getHex()).toBe(0xffffff);
  }
  // The frustum sits at the newest pose of its phone, never at older ones.
  expect(layer.group.getObjectByName("pose:a")?.position.x).toBe(4);
  // b has one pose: no line. a's line never jumps to b's pose (x = 2).
  expect(layer.group.getObjectByName("trail:b")).toBeUndefined();
  const line = layer.group.getObjectByName("trail:a") as Line2;
  const xs = ["instanceStart", "instanceEnd"].flatMap((name) => {
    const ends = line.geometry.getAttribute(name) as InterleavedBufferAttribute;
    return Array.from({ length: ends.count }, (_, i) => ends.getX(i));
  });
  expect(Math.min(...xs)).toBeCloseTo(1);
  expect(Math.max(...xs)).toBeCloseTo(4);
  expect(layer.group.getObjectByName("halo:a")).toBeDefined();
  // Scrubbing back redraws the path as it was.
  layer.frame?.(3);
  expect(layer.group.getObjectByName("pose:a")?.position.x).toBe(3);
  layer.frame?.(1);
  expect(layer.group.getObjectByName("trail:a")).toBeUndefined();
  expect(layer.group.children).toHaveLength(1);
  void layer.dispose?.();
});
test("the trail fades from the first pose to the newest", () => {
  const { colors } = trail([0, 1, 2, 3].map((x) => new Vector3(x, 0, 0)));
  expect(colors[0]).toBe(colors[2]);
  const brightness = (i: number) => colors[i * 3 + 2] ?? 0;
  const last = colors.length / 3 - 1;
  expect(brightness(0)).toBeLessThan(0.1 * brightness(last));
  for (let i = 1; i <= last; i++) expect(brightness(i)).toBeGreaterThanOrEqual(brightness(i - 1));
});
test("saved chunks survive late join and are removed by revisions", async () => {
  const { context, push, state } = fixture();
  const layer = mesh(context);
  push(1, "mesh:a:1", "mesh");
  layer.frame?.(1);
  await vi.waitFor(() => expect(layer.group.children).toHaveLength(1));
  state.apply({ op: "remove", id: "mesh:a:1", version: 2, ms: 2 });
  layer.frame?.(2);
  expect(layer.group.children).toHaveLength(0);
  void layer.dispose?.();
});
test("Live follows the publishing camera even with Cameras off", () => {
  const { context } = fixture();
  const layer = live(context);
  layer.packet?.("p", { kind: "pose", values: [2, 0, 1, 0, 0, 0, 1], ms: 1 }, 0xffb400);
  expect(layer.group.getObjectByName("live:p")?.position.x).toBe(2);
  layer.leave?.("p");
  expect(layer.group.getObjectByName("live:p")).toBeUndefined();
  void layer.dispose?.();
});

test("stage data-mesh counts both saved depth grids and the first live anchor", async () => {
  const { context, push } = fixture();
  const data = new ArrayBuffer(24 + 2 * 160 * 120 + 1);
  const view = new DataView(data);
  view.setUint32(0, 0x54324b46);
  view.setUint16(4, 160, true);
  view.setUint16(6, 120, true);
  [1, 1, 0.5, 0.5].forEach((v, i) => view.setFloat32(8 + 4 * i, v, true));
  [0, 1, 160].forEach((i) => view.setUint16(24 + 2 * i, 2000, true));
  context.preview.mockResolvedValue(data);
  const layer = mesh(context);
  const host = document.createElement("div");
  push(1, "kf:a:1");
  push(2, "kf:a:2");
  layer.frame?.(Infinity);
  await vi.waitFor(() => expect(layer.group.children).toHaveLength(2));
  reportMesh(host, layer.group);
  expect(host.dataset.mesh).toBe("2");
  expect(layer.group.children[0]?.position.x).toBe(1);
  // One distant anchor cannot replace this grid. The depth test should
  // yield to the mesh only on pixels covered by a closer chunk.
  layer.packet?.("a", liveChunk(1), 0);
  layer.frame?.(Infinity);
  reportMesh(host, layer.group);
  expect(host.dataset.mesh).toBe("3");
  expect(
    (layer.group.children[0] as Mesh<BufferGeometry, Material>).material.polygonOffsetUnits,
  ).toBeGreaterThan(1);
  void layer.dispose?.();
});

const triangle = (anchor: number, z: number) =>
  encode({
    kind: "add",
    anchor,
    color: 0,
    ms: 1,
    values: [0, 0, z, 1, 0, z, 0, 1, z],
    indices: [0, 1, 2],
  });

test("a coarse whole-place level draws first and covers chunks committed before it", async () => {
  const { context, push } = fixture();
  const level = (n: number) => {
    const out = new Uint8Array(triangle(1, 0).length * n);
    for (let i = 0; i < n; i++) out.set(triangle(i, i), i * triangle(1, 0).length);
    return out.buffer;
  };
  const bytes = vi.fn((path: string) => Promise.resolve(level(path.endsWith("/0") ? 1 : 3)));
  const layer = mesh({
    ...context,
    bytes,
    lod: Promise.resolve({
      version: 2,
      mesh: [
        { level: 1, triangles: 3, path: "/lod/mesh/1" },
        { level: 0, triangles: 1, path: "/lod/mesh/0" },
      ],
    }),
  });
  push(1, "mesh:a:1", "mesh");
  push(2, "mesh:a:2", "mesh");
  await vi.waitFor(() => expect(layer.group.userData.lod).toBe(2));
  expect(bytes.mock.calls.map((call) => call[0])).toEqual(["/lod/mesh/0", "/lod/mesh/1"]);
  const coarse = layer.group.getObjectByName("lod");
  expect(coarse?.children).toHaveLength(3);
  layer.frame?.(Infinity);
  expect(context.preview).not.toHaveBeenCalled();
  push(3, "mesh:a:3", "mesh");
  layer.frame?.(Infinity);
  await vi.waitFor(() => expect(layer.group.children).toHaveLength(2));
  expect(context.preview).toHaveBeenCalledTimes(1);
  void layer.dispose?.();
});

test("a live room anchor replaces its saved revision", async () => {
  const { context, push } = fixture();
  const layer = mesh(context);
  push(1, "mesh:phone:4", "mesh");
  layer.frame?.(1);
  await vi.waitFor(() => expect(layer.group.children).toHaveLength(1));
  layer.packet?.(
    "phone",
    {
      kind: "add",
      anchor: 4,
      color: 0,
      ms: 2,
      values: [0, 0, 0, 1, 0, 0, 0, 1, 0],
      indices: [0, 1, 2],
    },
    0,
  );
  layer.frame?.(1);
  expect(layer.group.children).toHaveLength(1);
  layer.packet?.("phone", { kind: "remove", anchor: 4, ms: 3 }, 0);
  layer.frame?.(1);
  await vi.waitFor(() => expect(layer.group.children).toHaveLength(1));
  void layer.dispose?.();
});

test("loads up to six chunks at once, nearest the camera first", () => {
  const { context, push } = fixture();
  context.preview.mockReturnValue(new Promise(() => undefined));
  context.camera.position.set(9, 0, 0);
  const layer = mesh(context);
  for (let v = 1; v <= 9; v++) push(v, "mesh:a:" + String(v), "mesh");
  layer.frame?.(Infinity);
  expect(context.preview.mock.calls.map((call) => (call as unknown[])[0])).toEqual([
    9, 8, 7, 6, 5, 4,
  ]);
  void layer.dispose?.();
});

test("removing a covered chunk drops the stale whole-place mesh", async () => {
  const { context, push, state } = fixture();
  push(1, "mesh:a:1", "mesh");
  const layer = mesh({
    ...context,
    bytes: () => Promise.resolve(triangle(1, 0).slice().buffer),
    lod: Promise.resolve({ version: 1, mesh: [{ level: 0, triangles: 1, path: "/lod/mesh/0" }] }),
  });
  await vi.waitFor(() => expect(layer.group.userData.lod).toBe(1));
  layer.frame?.(Infinity);
  state.apply({ op: "remove", id: "mesh:a:1", version: 2, ms: 2 });
  layer.frame?.(Infinity);
  expect(layer.group.getObjectByName("lod")).toBeUndefined();
  void layer.dispose?.();
});

test("the coarse level shares the manifest's fallback budget", async () => {
  vi.useFakeTimers();
  try {
    const { context, push } = fixture();
    push(1, "mesh:a:1", "mesh");
    let seen: AbortSignal | undefined;
    const bytes = vi.fn(
      (_path: string, signal: AbortSignal) =>
        new Promise<ArrayBuffer>((_, reject) => {
          seen = signal;
          signal.addEventListener("abort", () => reject(Error("aborted")), { once: true });
        }),
    );
    // The manifest itself took 1.2 s of the 1.5 s budget.
    const layer = mesh({
      ...context,
      bytes,
      lodDeadline: Date.now() + 300,
      lod: Promise.resolve({ version: 1, mesh: [{ level: 0, triangles: 1, path: "/lod/mesh/0" }] }),
    });
    await vi.advanceTimersByTimeAsync(0);
    expect(bytes).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(299);
    expect(seen?.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(2);
    expect(seen?.aborted).toBe(true);
    // Fallback: per-chunk previews load as before.
    layer.frame?.(Infinity);
    expect(context.preview).toHaveBeenCalledTimes(1);
    void layer.dispose?.();
  } finally {
    vi.useRealTimers();
  }
});

const liveChunk = (anchor: number): Packet => ({
  kind: "add",
  anchor,
  color: 0,
  ms: 2,
  values: [0, 0, 0, 1, 0, 0, 0, 1, 0],
  indices: [0, 1, 2],
});

test("a phone that leaves keeps its live mesh on screen until each stored chunk draws", async () => {
  const { context, push } = fixture();
  const reads: (() => void)[] = [];
  const bytes = await context.preview();
  context.preview.mockImplementation(() => new Promise((done) => reads.push(() => done(bytes))));
  const layer = mesh(context);
  for (const anchor of [1, 2]) {
    push(anchor, "mesh:phone:" + String(anchor), "mesh");
    layer.packet?.("phone", liveChunk(anchor), 0);
  }
  layer.frame?.(Infinity);
  expect(layer.group.children).toHaveLength(2);
  layer.leave?.("phone");
  layer.frame?.(Infinity);
  // Nothing vanishes while the stored copies load.
  expect(reads).toHaveLength(2);
  expect(layer.group.children).toHaveLength(2);
  // Stored chunks sit at x = version; live copies at the origin.
  const xs = () => layer.group.children.map((child) => child.position.x).sort();
  expect(xs()).toEqual([0, 0]);
  reads[0]?.();
  await vi.waitFor(() => expect(xs()).toEqual([0, 1]));
  reads[1]?.();
  await vi.waitFor(() => expect(xs()).toEqual([1, 2]));
  layer.frame?.(Infinity);
  expect(xs()).toEqual([1, 2]);
  void layer.dispose?.();
});

test("a removed live anchor with no stored chunk and nothing drawn over it goes after a minute", () => {
  vi.useFakeTimers();
  try {
    const { context } = fixture();
    const layer = mesh(context);
    layer.packet?.("phone", liveChunk(1), 0);
    layer.packet?.("phone", { kind: "remove", anchor: 1, ms: 3 }, 0);
    layer.frame?.(Infinity);
    expect(layer.group.children).toHaveLength(1);
    vi.advanceTimersByTime(60001);
    layer.frame?.(Infinity);
    expect(layer.group.children).toHaveLength(0);
    void layer.dispose?.();
  } finally {
    vi.useRealTimers();
  }
});

test("a non-mesh preview cannot release the live copy and duplicate removes add no timers", async () => {
  vi.useFakeTimers();
  try {
    const { context, push } = fixture();
    push(1, "mesh:phone:1", "mesh");
    const remove = { kind: "remove", anchor: 1, ms: 3 } as const;
    context.preview.mockResolvedValue(encode(remove).slice().buffer);
    const layer = mesh(context);
    layer.packet?.("phone", liveChunk(1), 0);
    layer.leave?.("phone");
    layer.frame?.(Infinity);
    await vi.advanceTimersByTimeAsync(15000);
    expect(layer.group.children).toHaveLength(1);
    const timers = vi.getTimerCount();
    layer.packet?.("phone", remove, 0);
    expect(vi.getTimerCount()).toBe(timers);
    await vi.advanceTimersByTimeAsync(30000);
    layer.frame?.(Infinity);
    expect(layer.group.children).toHaveLength(1);
    void layer.dispose?.();
    expect(vi.getTimerCount()).toBe(0);
  } finally {
    vi.useRealTimers();
  }
});

test("disposal cancels holds and frees the live surface and wire once", () => {
  vi.useFakeTimers();
  try {
    const { context } = fixture();
    const layer = mesh(context);
    layer.packet?.("phone", liveChunk(1), 0);
    layer.leave?.("phone");
    layer.frame?.(Infinity);
    const surface = layer.group.children[0] as Mesh<BufferGeometry, Material>;
    const wire = surface.children[0] as LineSegments<BufferGeometry, Material>;
    const disposals = [surface.geometry, surface.material, wire.geometry, wire.material].map(
      (resource) => vi.spyOn(resource, "dispose"),
    );
    void layer.dispose?.();
    for (const spy of disposals) expect(spy).toHaveBeenCalledOnce();
    expect(vi.getTimerCount()).toBe(0);
  } finally {
    vi.useRealTimers();
  }
});

test("a newer stored version arriving after handoff swaps surfaces without a blank frame", async () => {
  const { context, push } = fixture();
  const layer = mesh(context);
  push(1, "mesh:phone:1", "mesh");
  layer.packet?.("phone", liveChunk(1), 0);
  layer.leave?.("phone");
  layer.frame?.(Infinity);
  await vi.waitFor(() => expect(layer.group.children[0]?.position.x).toBe(1));
  push(2, "mesh:phone:1", "mesh");
  layer.frame?.(Infinity);
  expect(layer.group.children[0]?.position.x).toBe(1);
  await vi.waitFor(() => expect(layer.group.children[0]?.position.x).toBe(2));
  expect(layer.group.children).toHaveLength(1);
  void layer.dispose?.();
});

test("a coarse level releases its live chunk only after the bundle draws", async () => {
  const { context, push } = fixture();
  push(1, "mesh:phone:1", "mesh");
  const layer = mesh({
    ...context,
    bytes: () => Promise.resolve(triangle(1, 0).slice().buffer),
    lod: Promise.resolve({ version: 1, mesh: [{ level: 0, triangles: 1, path: "/lod/mesh/0" }] }),
  });
  layer.packet?.("phone", liveChunk(1), 0);
  layer.leave?.("phone");
  layer.frame?.(Infinity);
  expect(layer.group.children).toHaveLength(1);
  await vi.waitFor(() => expect(layer.group.userData.lod).toBe(1));
  layer.frame?.(Infinity);
  expect(layer.group.children).toHaveLength(2);
  layer.group
    .getObjectByName("lod")
    ?.traverse((node) =>
      node.onAfterRender(...([] as unknown as Parameters<typeof node.onAfterRender>)),
    );
  layer.frame?.(Infinity);
  expect(layer.group.children.map((child) => child.name)).toEqual(["lod"]);
  expect(context.preview).not.toHaveBeenCalled();
  void layer.dispose?.();
});

test("long camera trails bound the draw cost and keep both endpoints", () => {
  const poses = Array.from({ length: 10001 }, (_, i) => new Vector3(i, 0, 0));
  const { positions, colors } = trail(poses);
  expect(positions.length).toBeLessThanOrEqual(4097 * 3);
  expect(colors.length).toBe(positions.length);
  expect(positions[0]).toBe(0);
  expect(positions.at(-3)).toBe(10000);
});

test("rewinding disposes the shared trail geometry once and retains materials until close", () => {
  const { context, push } = fixture();
  const layer = cameras(context);
  push(1, "kf:a:0");
  push(2, "kf:a:1");
  layer.frame?.(2);
  const line = layer.group.getObjectByName("trail:a") as Line2;
  const halo = layer.group.getObjectByName("halo:a") as Line2;
  const dispose = vi.spyOn(line.geometry, "dispose");
  const materials = [line, halo].map((part) => vi.spyOn(part.material, "dispose"));
  layer.frame?.(2);
  expect(dispose).not.toHaveBeenCalled();
  layer.frame?.(0);
  expect(layer.group.children).toHaveLength(0);
  expect(dispose).toHaveBeenCalledOnce();
  for (const spy of materials) expect(spy).not.toHaveBeenCalled();
  void layer.dispose?.();
  for (const spy of materials) expect(spy).toHaveBeenCalledOnce();
});

test("a covered chunk's revision keeps the coarse level until its replacement chunks draw", async () => {
  const { context, push } = fixture();
  push(1, "mesh:a:1", "mesh");
  push(2, "mesh:a:2", "mesh");
  const reads: (() => void)[] = [];
  const data = await context.preview();
  context.preview.mockImplementation(() => new Promise((done) => reads.push(() => done(data))));
  const layer = mesh({
    ...context,
    bytes: () => Promise.resolve(triangle(1, 0).slice().buffer),
    lod: Promise.resolve({ version: 2, mesh: [{ level: 0, triangles: 1, path: "/lod/mesh/0" }] }),
  });
  await vi.waitFor(() => expect(layer.group.userData.lod).toBe(1));
  layer.frame?.(Infinity);
  // The phone revises one covered chunk, as it does every couple of seconds.
  push(3, "mesh:a:1", "mesh");
  layer.frame?.(Infinity);
  // Nothing blanks while the chunks load one by one.
  expect(layer.group.getObjectByName("lod-stale")).toBeDefined();
  expect(reads).toHaveLength(2);
  reads[0]?.();
  await vi.waitFor(() => expect(layer.group.children).toHaveLength(2));
  layer.frame?.(Infinity);
  expect(layer.group.getObjectByName("lod-stale")).toBeDefined();
  reads[1]?.();
  await vi.waitFor(() => expect(layer.group.children).toHaveLength(3));
  layer.frame?.(Infinity);
  expect(layer.group.getObjectByName("lod-stale")).toBeDefined();
  layer.group.traverse((node) =>
    node.onAfterRender(...([] as unknown as Parameters<typeof node.onAfterRender>)),
  );
  layer.frame?.(Infinity);
  // Every chunk is on screen: only now does the stale whole-place level go.
  expect(layer.group.getObjectByName("lod-stale")).toBeUndefined();
  expect(layer.group.children).toHaveLength(2);
  void layer.dispose?.();
});

test("a removed live chunk stays until its replacement draws, however long that takes", async () => {
  vi.useFakeTimers();
  try {
    const { context, push } = fixture();
    push(1, "mesh:phone:1", "mesh");
    context.preview.mockReturnValue(new Promise(() => undefined));
    const layer = mesh(context);
    layer.packet?.("phone", liveChunk(1), 0);
    layer.packet?.("phone", liveChunk(2), 0);
    layer.leave?.("phone");
    layer.frame?.(Infinity);
    // A big scan's round-robin takes tens of seconds to resend a batch.
    await vi.advanceTimersByTimeAsync(40000);
    layer.frame?.(Infinity);
    expect(layer.group.children).toHaveLength(2);
    void layer.dispose?.();
    expect(vi.getTimerCount()).toBe(0);
  } finally {
    vi.useRealTimers();
  }
});

test("a removed live anchor with no stored chunk stays until an overlapping batch replaces it", () => {
  vi.useFakeTimers();
  try {
    const { context } = fixture();
    const layer = mesh(context);
    layer.packet?.("phone", liveChunk(1), 0);
    layer.packet?.("phone", { kind: "remove", anchor: 1, ms: 3 }, 0);
    layer.frame?.(Infinity);
    vi.advanceTimersByTime(30000);
    layer.frame?.(Infinity);
    expect(layer.group.children).toHaveLength(1);
    // The replacement batch covers the same surface under a new anchor.
    layer.packet?.("phone", liveChunk(7), 0);
    layer.frame?.(Infinity);
    expect(layer.group.children).toHaveLength(1);
    void layer.dispose?.();
  } finally {
    vi.useRealTimers();
  }
});

test("a new anchor on revisit does not fetch unrelated old depth grids", () => {
  const { context, push } = fixture();
  const layer = mesh(context);
  push(1, "kf:older:1");
  push(2, "mesh:older:1", "mesh");
  layer.packet?.("new", liveChunk(1), 0);
  layer.frame?.(Infinity);
  expect(context.preview).toHaveBeenCalledTimes(1);
  void layer.dispose?.();
});

test("live detail coalesces before building and retains the last drawn surface through a swap", () => {
  const { context } = fixture();
  const layer = mesh(context);
  const face = {
    ...liveChunk(1),
    kind: "add" as const,
    anchor: 1,
    values: [0, 0, 0, 1, 0, 0, 0, 1, 0],
    indices: [0, 1, 2],
    color: 0,
  };
  layer.previewMesh?.("a", face);
  layer.frame?.(Infinity);
  const old = layer.group.children[0]!;
  const draw = (node: typeof old) =>
    node.onAfterRender(...([] as unknown as Parameters<typeof node.onAfterRender>));
  draw(old);
  for (let i = 1; i <= 12; i++)
    layer.packet?.("a", { ...face, values: [0, 0, i, 1, 0, i, 0, 1, i] }, 0);
  expect(layer.group.children).toEqual([old]);
  layer.frame?.(Infinity);
  expect(layer.group.children).toHaveLength(2);
  const next = layer.group.children[1] as Mesh;
  expect(next.geometry.getAttribute("position").getZ(0)).toBe(12);
  const incomingMaterial = next.material as Material;
  expect(incomingMaterial.colorWrite).toBe(false);
  expect(incomingMaterial.depthWrite).toBe(false);
  layer.frame?.(Infinity);
  expect(old.parent).toBe(layer.group);
  draw(next);
  layer.frame?.(Infinity);
  expect(old.parent).toBeNull();
  expect(incomingMaterial.colorWrite).toBe(true);
  expect(incomingMaterial.depthWrite).toBe(true);
  layer.previewMesh?.("a", face);
  layer.frame?.(Infinity);
  expect(layer.group.children).toEqual([next]);
  void layer.dispose?.();
});

test("live geometry has a per-frame budget and drains on later frames", () => {
  const { context } = fixture();
  const layer = mesh(context);
  for (let id = 1; id <= 12; id++) layer.packet?.("phone", liveChunk(id), 0);
  expect(layer.group.children).toHaveLength(0);
  layer.frame?.(Infinity);
  expect(layer.group.children).toHaveLength(4);
  layer.frame?.(Infinity);
  layer.frame?.(Infinity);
  expect(layer.group.children).toHaveLength(12);
  void layer.dispose?.();
});

test("a saved part stays visible while its live replacement waits behind the frame budget", async () => {
  const { context, push } = fixture();
  push(1, "mesh:phone:5", "mesh");
  const layer = mesh(context);
  layer.frame?.(Infinity);
  await vi.waitFor(() => expect(layer.group.children).toHaveLength(1));
  const saved = layer.group.children[0]!;
  saved.onAfterRender(...([] as unknown as Parameters<typeof saved.onAfterRender>));
  for (let id = 1; id <= 5; id++) layer.packet?.("phone", liveChunk(id), 0);
  layer.frame?.(Infinity);
  expect(saved.parent).toBe(layer.group);
  layer.frame?.(Infinity);
  expect(saved.parent).toBe(layer.group);
  void layer.dispose?.();
});

test.each(["failed", "empty", "remove"])(
  "chunk read (%s) releases the stale level after the other chunks draw",
  async (failure) => {
    const { context, push } = fixture();
    push(1, "mesh:a:1", "mesh");
    push(2, "mesh:a:2", "mesh");
    const layer = mesh({
      ...context,
      bytes: () => Promise.resolve(triangle(1, 0).slice().buffer),
      lod: Promise.resolve({ version: 2, mesh: [{ level: 0, triangles: 1, path: "/lod/mesh/0" }] }),
    });
    await vi.waitFor(() => expect(layer.group.userData.lod).toBe(1));
    if (failure === "failed") context.preview.mockRejectedValueOnce(Error("missing"));
    else {
      const packet =
        failure === "remove"
          ? encode({ kind: "remove", anchor: 2, ms: 3 })
          : encode({ kind: "add", anchor: 2, ms: 3, color: 0, values: [], indices: [] });
      context.preview.mockResolvedValueOnce(packet.slice().buffer);
    }
    push(3, "mesh:a:1", "mesh");
    layer.frame?.(Infinity);
    await vi.waitFor(() => expect(layer.group.children).toHaveLength(2));
    layer.frame?.(Infinity);
    expect(layer.group.getObjectByName("lod-stale")).toBeDefined();
    layer.group.traverse((node) =>
      node.onAfterRender(...([] as unknown as Parameters<typeof node.onAfterRender>)),
    );
    layer.frame?.(Infinity);
    expect(layer.group.getObjectByName("lod-stale")).toBeUndefined();
    expect(layer.group.children).toHaveLength(1);
    void layer.dispose?.();
  },
);

test("while a scan runs, a batch that comes back as another piece leaves no hole", () => {
  const { context, state } = fixture();
  const scan = { id: "s", sensorId: "a", pose: [0, 0, 0, 0, 0, 0, 1], stoppedAt: null };
  const original = state.store.getState();
  state.store.setState({ ...original, scans: [scan] as never });
  const layer = meshWith(context, grey({}));
  // Two halves of one wall. The phone renumbers them: batch 1 comes back as the right half.
  const half = (anchor: number, x: number): Packet => ({
    kind: "add",
    anchor,
    color: 0,
    ms: 1,
    values: [x, 0, -2, x + 1, 0, -2, x + 1, 1, -2, x, 1, -2],
    indices: [0, 1, 2, 0, 2, 3],
  });
  const draw = () => {
    layer.frame?.(Infinity);
    layer.group.traverseVisible((node) =>
      node.onAfterRender(...([] as unknown as Parameters<typeof node.onAfterRender>)),
    );
    layer.frame?.(Infinity);
  };
  const piece = (x: number) =>
    [new Vector3(x, 0.5, -2), new Vector3(x + 0.03, 0.5, -2), new Vector3(x, 0.53, -2)] as const;
  const triangles = () => {
    let n = 0;
    layer.group.traverseVisible((node) => {
      const index = (node as Mesh).isMesh ? (node as Mesh).geometry.index : null;
      for (let i = 0; index && i < index.count; i += 3)
        if (index.getX(i) !== index.getX(i + 1)) n++;
    });
    return n;
  };
  layer.packet?.("a", half(1, 0), 0);
  draw();
  expect(triangles()).toBe(2);
  layer.packet?.("a", half(1, 1), 0);
  draw();
  expect(layer.drawn?.covers(...piece(1.5))).toBe(true);
  // The left half has no newer surface yet: it stays.
  expect(triangles()).toBe(4);
  layer.packet?.("a", half(2, 0), 0);
  draw();
  expect(triangles()).toBe(4);
  // Once the scan has stopped, a revision is the whole truth.
  state.store.setState({ ...original, scans: [{ ...scan, stoppedAt: "now" }] as never });
  layer.packet?.("a", half(2, 5), 0);
  draw();
  expect(triangles()).toBe(4);
  void layer.dispose?.();
});

const render = (node: { traverse: (visit: (node: unknown) => void) => void }) =>
  node.traverse((child) => {
    const surface = child as Mesh;
    if ((child as { isMesh?: boolean }).isMesh)
      surface.onAfterRender(...([] as unknown as Parameters<typeof surface.onAfterRender>));
  });

test("a fused block is replaced whole and leaves no piece of the old one behind", () => {
  const { context, state } = fixture();
  state.store.setState({
    scans: [
      { id: "scan", sensorId: "phone", pose: [0, 0, 0, 0, 0, 0, 1], stoppedAt: null },
    ] as never,
  });
  const layer = mesh(context);
  const far = { ...liveChunk(FUSED), values: [9, 0, 0, 10, 0, 0, 9, 1, 0] };
  layer.packet?.("phone", liveChunk(FUSED), 0);
  layer.frame?.(Infinity);
  render(layer.group);
  layer.frame?.(Infinity);
  layer.packet?.("phone", far, 0);
  layer.frame?.(Infinity);
  // The old one stays until the new one has drawn.
  expect(layer.group.children).toHaveLength(2);
  render(layer.group);
  layer.frame?.(Infinity);
  expect(layer.group.children).toHaveLength(1);
  void layer.dispose?.();
});

test("a fused block found empty goes at once, its stored copy too", async () => {
  const { context, push, state } = fixture();
  const layer = mesh(context);
  const id = "mesh:phone:" + String(FUSED);
  push(1, id, "mesh");
  layer.packet?.("phone", liveChunk(FUSED), 0);
  layer.frame?.(Infinity);
  expect(layer.group.children).toHaveLength(1);
  layer.packet?.("phone", { kind: "remove", anchor: FUSED, ms: 3 }, 0);
  expect(layer.group.children).toHaveLength(0);
  // The store catches up a moment later: nothing may flash back meanwhile.
  layer.frame?.(Infinity);
  await Promise.resolve();
  layer.frame?.(Infinity);
  expect(context.preview).not.toHaveBeenCalled();
  expect(layer.group.children).toHaveLength(0);
  state.apply({ op: "remove", id, version: 2, ms: 2 });
  layer.frame?.(Infinity);
  push(3, id, "mesh");
  layer.frame?.(Infinity);
  await vi.waitFor(() => expect(layer.group.children).toHaveLength(1));
  void layer.dispose?.();
});

test("a fused surface clears away the phone's own batches from before it", () => {
  vi.useFakeTimers();
  try {
    const { context, push } = fixture();
    const layer = mesh(context);
    const batch = { ...liveChunk(1), values: [50, 0, 0, 51, 0, 0, 50, 1, 0] };
    push(1, "mesh:phone:1", "mesh");
    layer.packet?.("phone", batch, 0);
    layer.packet?.("phone", liveChunk(FUSED), 0);
    layer.packet?.("phone", { kind: "remove", anchor: 1, ms: 3 }, 0);
    layer.frame?.(Infinity);
    render(layer.group);
    layer.frame?.(Infinity);
    expect(layer.group.children).toHaveLength(2);
    vi.advanceTimersByTime(3001);
    layer.frame?.(Infinity);
    const live = layer.group.children.filter((child) => child.position.x === 0);
    expect(live).toHaveLength(1);
    void layer.dispose?.();
  } finally {
    vi.useRealTimers();
  }
});
