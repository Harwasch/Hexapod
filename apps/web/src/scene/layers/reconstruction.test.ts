import { expect, test, vi } from "vitest";
import { PerspectiveCamera, type WebGLRenderer, LineSegments } from "three";
import { encode } from "@twin/live";
import { memory, type Element } from "../store";
import { cameras } from "./cameras";
import { mesh } from "./mesh";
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

test("each recorded pose has a frustum and paths never jump between phones", () => {
  const { context, push } = fixture();
  const layer = cameras(context);
  push(1, "kf:a:0");
  push(2, "kf:b:0");
  push(3, "kf:a:1");
  layer.frame?.(3);
  expect(layer.group.userData.keyframes).toBe(3);
  const lines = layer.group.children.find((child) => child instanceof LineSegments) as LineSegments;
  expect(lines?.geometry.getAttribute("position").count).toBe(3 * 16 + 2);
  layer.frame?.(2);
  expect(lines?.geometry.getAttribute("position").count).toBe(2 * 16);
  void layer.dispose?.();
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

test("Mesh recovers triangles from a full-size saved LiDAR grid in camera coordinates", async () => {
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
  push(1, "kf:a:1");
  layer.frame?.(1);
  await vi.waitFor(() => expect(layer.group.children[0]?.position.x).toBe(1));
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

const liveChunk = (anchor: number) =>
  ({
    kind: "add",
    anchor,
    color: 0,
    ms: 2,
    values: [0, 0, 0, 1, 0, 0, 0, 1, 0],
    indices: [0, 1, 2],
  }) as const;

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

test("a removed live anchor with no stored chunk goes after a short grace", () => {
  vi.useFakeTimers();
  try {
    const { context } = fixture();
    const layer = mesh(context);
    layer.packet?.("phone", liveChunk(1), 0);
    layer.packet?.("phone", { kind: "remove", anchor: 1, ms: 3 }, 0);
    layer.frame?.(Infinity);
    expect(layer.group.children).toHaveLength(1);
    vi.advanceTimersByTime(5001);
    layer.frame?.(Infinity);
    expect(layer.group.children).toHaveLength(0);
    void layer.dispose?.();
  } finally {
    vi.useRealTimers();
  }
});
