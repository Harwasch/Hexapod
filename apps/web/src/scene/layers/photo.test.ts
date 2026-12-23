import { expect, test, vi } from "vitest";
import {
  Group,
  PerspectiveCamera,
  Scene,
  type WebGLRenderer,
  type Mesh,
  type BufferGeometry,
  type MeshBasicMaterial,
} from "three";
import { memory } from "../store";
import { depthPatch, inverted, turnUv, upright } from "./patch";
import { photo } from "./photo";

vi.mock("../../view/liveSpark", () => ({
  consoleSpark: () => Object.assign(new Group(), { dispose: vi.fn() }),
  consoleSplat: (bytes: Uint8Array) =>
    Object.assign(new Group(), {
      name: "spz-" + String(bytes[0]),
      dispose: vi.fn(),
      initialized: Promise.resolve(),
    }),
  quiesceSpark: () => Promise.resolve(),
}));

function patchBytes() {
  const bytes = new ArrayBuffer(33);
  const view = new DataView(bytes);
  view.setUint32(0, 0x54324b46);
  view.setUint16(4, 2, true);
  view.setUint16(6, 2, true);
  [1, 1, 0.5, 0.5].forEach((v, i) => view.setFloat32(8 + i * 4, v, true));
  [2000, 2000, 2000, 3000].forEach((v, i) => view.setUint16(24 + i * 2, v, true));
  return bytes;
}

test("projection uses depth pixel centres and never stretches across a hole or step", () => {
  const bytes = patchBytes();
  const view = new DataView(bytes);
  const { geometry, jpeg } = depthPatch(bytes);
  expect(geometry.index?.count).toBe(3);
  expect([...geometry.getAttribute("position").array].slice(0, 3)).toEqual([-0.5, 0.5, -2]);
  expect([...geometry.getAttribute("uv").array].slice(0, 2)).toEqual([0.25, 0.25]);
  expect(jpeg.byteLength).toBe(1);
  view.setUint16(24, 0, true);
  expect(depthPatch(bytes).geometry.index?.count).toBe(0);
  expect(() => depthPatch(bytes.slice(0, 30))).toThrow();
});

// Office: old video keyframes were stored portrait against 16:9 landscape intrinsics.
test("a keyframe turned from its intrinsics samples the turned image where the sensor saw", () => {
  expect(inverted(640, 1138, 0.679, 1.207)).toBe(true);
  expect(inverted(640, 360, 0.679, 1.207)).toBe(false);
  expect(inverted(640, 1138, 1, 1)).toBe(false);
  const s = Math.SQRT1_2;
  // Held upright: the image's +X points down, so the phone published 90.
  expect(upright([0, 0, 0, 0, 0, -s, s], true)).toBe(90);
  expect(upright([0, 0, 0, 0, 0, s, s], true)).toBe(270);
  expect(upright([0, 0, 0, 0, 0, 1, 0], false)).toBe(180);
  expect(upright([0, 0, 0, 0, 0, 0, 1], false)).toBe(0);
  // The sensor's top-left corner sits top-right once the image is turned clockwise.
  const uv = new Float32Array([0, 0, 1, 0]);
  turnUv(uv, 90);
  expect([...uv]).toEqual([1, 0, 1, 1]);
  const back = new Float32Array([0, 0]);
  turnUv(back, 270);
  expect([...back]).toEqual([0, 1]);
});

test("an obsolete decode cannot remove a newer tile or a neighbour, including on seek", async () => {
  const state = memory();
  let resume: () => void = () => undefined;
  const slow = new Promise<void>((resolve) => {
    resume = resolve;
  });
  const layer = photo({
    read: vi.fn(),
    state,
    camera: new PerspectiveCamera(),
    renderer: { domElement: document.createElement("canvas") } as WebGLRenderer,
    invalidate: vi.fn(),
    preview: async (version) => {
      if (version === 3) await slow;
      return new Uint8Array([version]).buffer;
    },
  });
  const draw = (ms: number) => layer.frame?.(ms);
  const tiles = () =>
    layer.group.children
      .map((child) => child.name)
      .filter(Boolean)
      .sort();
  const put = (id: string, version: number) =>
    state.apply({
      op: "upsert",
      ms: version,
      version,
      element: {
        id,
        version,
        createdAt: new Date(version).toISOString(),
        supersededAt: null,
        layer: "photo",
        class: "spz",
        pose: [],
        bounds: [],
        evidenceRefs: [],
        provenance: "inferred",
      },
    });
  put("a", 1);
  put("b", 2);
  draw(2);
  await vi.waitFor(() => expect(tiles()).toEqual(["spz-1", "spz-2"]));
  put("a", 3);
  draw(3);
  expect(tiles()).toEqual(["spz-1", "spz-2"]);
  put("a", 4);
  draw(4);
  resume();
  await vi.waitFor(() => {
    draw(4);
    expect(tiles()).toEqual(["spz-2", "spz-4"]);
  });
  draw(2);
  await vi.waitFor(() => expect(tiles()).toEqual(["spz-1", "spz-2"]));
  draw(0);
  expect(tiles()).toEqual([]);
  await layer.dispose?.();
});

test("only a displayed tile fades its own supporting photo", async () => {
  const state = memory();
  const renderer = { domElement: document.createElement("canvas") } as WebGLRenderer;
  const textureClose = vi.fn();
  vi.stubGlobal("createImageBitmap", () => Promise.resolve({ close: textureClose }));
  const clock = vi.spyOn(performance, "now").mockReturnValue(100);
  const layer = photo({
    read: vi.fn(),
    state,
    renderer,
    camera: new PerspectiveCamera(),
    invalidate: vi.fn(),
    preview: (version) =>
      Promise.resolve(version === 3 ? new Uint8Array([3]).buffer : patchBytes()),
  });
  const put = (id: string, version: number, refs: string[]) =>
    state.apply({
      op: "upsert",
      ms: version,
      version,
      element: {
        id,
        version,
        createdAt: new Date(version).toISOString(),
        supersededAt: null,
        layer: "photo",
        class: refs.length ? "spz" : "keyframe",
        pose: [0, 0, 0, 0, 0, 0, 1],
        bounds: [],
        evidenceRefs: refs,
        provenance: refs.length ? "inferred" : "observed",
      },
    });
  try {
    put("f1", 1, []);
    put("f2", 2, []);
    layer.frame?.(2);
    await vi.waitFor(() => expect(layer.group.children).toHaveLength(2));
    put("tile", 3, ["f1"]);
    layer.frame?.(3);
    await vi.waitFor(() => expect(layer.group.children).toHaveLength(4));
    const spark = layer.group.children[2];
    const tile = layer.group.children[3];
    if (!spark || !tile) throw Error("missing tile");
    clock.mockReturnValue(1000);
    layer.frame?.(3);
    expect(renderer.domElement.dataset.patches).toBe("2");
    Object.assign(spark, { activeSplats: 1, display: { mapping: [{ node: tile, count: 1 }] } });
    const patch = layer.group.children[0] as Mesh<BufferGeometry, MeshBasicMaterial>;
    spark.onAfterRender(
      renderer,
      new Scene(),
      new PerspectiveCamera(),
      patch.geometry,
      patch.material,
      new Group(),
    );
    clock.mockReturnValue(1275);
    layer.frame?.(3);
    expect(patch.material.opacity).toBe(0.5);
    clock.mockReturnValue(1550);
    layer.frame?.(3);
    expect(renderer.domElement.dataset.patches).toBe("1");
    expect(textureClose).toHaveBeenCalledTimes(1);
  } finally {
    clock.mockRestore();
    vi.unstubAllGlobals();
    await layer.dispose?.();
  }
});

test("with a manifest, coarse photos load everywhere first, then full frames replace them", async () => {
  const state = memory();
  vi.stubGlobal("createImageBitmap", () => Promise.resolve({ close: vi.fn() }));
  const requests: string[] = [];
  const renderer = { domElement: document.createElement("canvas") } as WebGLRenderer;
  const layer = photo({
    read: vi.fn(),
    state,
    renderer,
    camera: new PerspectiveCamera(),
    invalidate: vi.fn(),
    lod: Promise.resolve({ version: 3, mesh: [], photoMax: 256 }),
    preview: (version, _signal, max) => {
      requests.push(String(version) + (max ? "@" + String(max) : ""));
      return Promise.resolve(patchBytes());
    },
  });
  for (const version of [1, 2, 3])
    state.apply({
      op: "upsert",
      ms: version,
      version,
      element: {
        id: "kf:p:" + String(version),
        version,
        createdAt: new Date(version).toISOString(),
        supersededAt: null,
        layer: "photo",
        class: version === 3 ? "spz" : "keyframe",
        pose: [0, 0, 0, 0, 0, 0, 1],
        bounds: [],
        // The tile covers keyframe 2, but has not drawn yet.
        evidenceRefs: version === 3 ? ["kf:p:2"] : [],
        provenance: "observed",
      },
    });
  try {
    await Promise.resolve();
    await vi.waitFor(() => {
      layer.frame?.(Infinity);
      expect(requests).toContain("1");
    });
    expect(requests.slice(0, 2).sort()).toEqual(["1@256", "2@256"]);
    // Keyframe 2 is covered by a tile, so it never fetches a full frame.
    expect(requests).not.toContain("2");
    expect(renderer.domElement.dataset.patches).toBe("2");
  } finally {
    vi.unstubAllGlobals();
    await layer.dispose?.();
  }
});

// Office: its first splat tiles were fitted from turned, clipped photos.
test("a tile fitted from photos corrected on read never replaces them", async () => {
  const state = memory();
  vi.stubGlobal("createImageBitmap", () => Promise.resolve({ close: vi.fn() }));
  const fixedOnRead = () => {
    const comment = new TextEncoder().encode("T2KF sensor full-range on read");
    const head = new Uint8Array(patchBytes()).slice(0, 32);
    const jpeg = new Uint8Array([0xff, 0xd8, 0xff, 0xfe, 0, comment.length + 2, ...comment]);
    return new Uint8Array([...head, ...jpeg]).buffer;
  };
  const layer = photo({
    read: vi.fn(),
    state,
    renderer: { domElement: document.createElement("canvas") } as WebGLRenderer,
    camera: new PerspectiveCamera(),
    invalidate: vi.fn(),
    preview: (version) =>
      Promise.resolve(
        version === 1
          ? fixedOnRead()
          : version >= 3
            ? new Uint8Array([version]).buffer
            : patchBytes(),
      ),
  });
  const put = (id: string, version: number, refs: string[]) =>
    state.apply({
      op: "upsert",
      ms: version,
      version,
      element: {
        id,
        version,
        createdAt: new Date(version).toISOString(),
        supersededAt: null,
        layer: "photo",
        class: refs.length ? "spz" : "keyframe",
        pose: [0, 0, 0, 0, 0, 0, 1],
        bounds: [],
        evidenceRefs: refs,
        provenance: refs.length ? "inferred" : "observed",
      },
    });
  const names = () => layer.group.children.map((c) => c.name).filter(Boolean);
  try {
    put("kf:p:1", 1, []);
    put("kf:p:2", 2, []);
    put("stale", 3, ["kf:p:1", "kf:p:2"]);
    put("fresh", 4, ["kf:p:2"]);
    await vi.waitFor(() => {
      layer.frame?.(4);
      expect(names()).toEqual(["spz-4"]);
    });
    expect(layer.group.children.filter((c) => !c.name)).toHaveLength(3); // 2 photos + Spark
  } finally {
    vi.unstubAllGlobals();
    await layer.dispose?.();
  }
});
