import { afterEach, expect, test, vi } from "vitest";
import * as T from "three";
import { GLTFLoader, type GLTF } from "three/examples/jsm/loaders/GLTFLoader.js";
import { models } from "../layers/models";
import { real } from "../layers/real";
import type { Context } from "../layers/layer";
import { memory, type Element, type Snapshot } from "../store";
import { comparison } from "./comparison";

afterEach(() => {
  vi.restoreAllMocks();
});

const MB = 2 ** 20;
function room(cap: number, sizes: number[]) {
  const textures = new Set<() => void>();
  vi.spyOn(GLTFLoader.prototype, "parseAsync").mockImplementation((data) => {
    if (typeof data === "string") throw Error("Binary tile expected");
    // A texture with measured dimensions but no pixel allocation.
    const map = new T.Texture();
    map.image = { width: 1024, height: (new Uint16Array(data)[0] ?? 0) * 256 };
    map.generateMipmaps = false;
    const freed = vi.fn<() => void>();
    textures.add(freed);
    map.addEventListener("dispose", freed);
    const scene = new T.Group().add(
      new T.Mesh(new T.BufferGeometry(), new T.MeshBasicMaterial({ map })),
    );
    return Promise.resolve({ scene } as GLTF);
  });
  const createdAt = new Date(0).toISOString();
  const elements = sizes.map((_, lod): Element => ({
    id: "real:a:lod" + String(lod),
    layer: "real",
    class: "mesh-lod",
    lod,
    url: "/" + String(lod),
    createdAt,
    evidenceRefs: [],
    bounds: [],
    version: lod + 1,
    provenance: "observed",
    pose: [0, 0, 0, 0, 0, 0, 1],
    supersededAt: null,
  }));
  const state = memory();
  state.store.setState({ elements });
  const bytes = vi.fn((url: string) =>
    Promise.resolve(new Uint16Array([sizes[Number(url.slice(1))] ?? 1]).buffer),
  );
  const cache = models();
  const camera = new T.PerspectiveCamera();
  const context: Context = {
    bytes,
    state,
    camera,
    models: cache,
    preview: vi.fn(),
    read: vi.fn(),
    invalidate: vi.fn(),
    gpu: { cap: cap * MB, used: () => 0, over: () => false },
    renderer: {
      domElement: document.createElement("canvas"),
      getSize: () => ({ x: 600, y: 400 }),
      render: vi.fn(),
      setScissorTest: vi.fn(),
      setScissor: vi.fn(),
    } as unknown as T.WebGLRenderer,
  };
  const live = real(context);
  function complete() {
    live.frame?.(Infinity);
    expect(cache.tiles.size).toBe(sizes.length);
  }
  const snapshot: Snapshot = {
    elements,
    scans: [],
    events: [],
    sensors: [],
    scene: { id: "room", name: "Room", version: 1, createdAt },
  };
  return { complete, live, bytes, cache, context, camera, instant: { t: 10, snapshot }, textures };
}

test.each([
  { cap: 384, sizes: [170, 280, 770], levels: 1, retained: 0 },
  { cap: 640, sizes: [170, 280, 770], levels: 1, retained: 1 },
  { cap: 1536, sizes: [100, 200, 500], levels: 2, retained: 3 },
  { cap: 1536, sizes: [100, 120, 140], levels: 3, retained: 3 },
])(
  "Compare fits both dates within $cap MB and restores the live model",
  async ({ cap, sizes, levels, retained }) => {
    const { complete, live, bytes, cache, context, camera, instant, textures } = room(cap, sizes);
    await vi.waitFor(complete);
    bytes.mockClear();
    const pair = comparison(context, instant, instant);
    await vi.waitFor(() => {
      pair.render(camera, false);
      expect(pair.bytes() / MB).toBe(2 * sizes.slice(0, levels).reduce((a, b) => a + b));
    });
    expect(bytes).toHaveBeenCalledTimes(2 * levels);
    expect(cache.tiles.size).toBe(retained);
    pair.dispose();
    const held = [...textures].filter((f) => vi.mocked(f).mock.calls.length === 0);
    expect(held).toHaveLength(retained);
    await vi.waitFor(complete);
    await live.dispose?.();
    for (const freed of textures) expect(freed).toHaveBeenCalledOnce();
  },
);

test("a phone keeps the lowest complete level per scan and ignores old revisions", async () => {
  const { instant, context, camera, bytes } = room(640, [10, 20, 30]);
  const rows = instant.snapshot.elements;
  rows.push(
    ...rows.slice(1).map((r) => ({
      ...r,
      id: r.id.replace(":a:", ":b:"),
      url: "/b" + String(r.version),
    })),
  );
  rows.push({ ...rows[0]!, id: "real:a:lod0:tile2", url: "/other" });
  rows.push({
    ...rows[0]!,
    id: "real:b:lod0",
    url: "/old",
    supersededAt: new Date(1).toISOString(),
  });
  const pair = comparison(context, instant, instant);
  await vi.waitFor(() => {
    pair.render(camera, false);
    expect(bytes.mock.calls.map(([url]) => url).sort()).toEqual([
      "/0",
      "/0",
      "/b2",
      "/b2",
      "/other",
      "/other",
    ]);
  });
  pair.dispose();
});
