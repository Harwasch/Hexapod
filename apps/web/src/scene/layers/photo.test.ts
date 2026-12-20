import { expect, test, vi } from "vitest";
import { Group, PerspectiveCamera, type WebGLRenderer } from "three";
import { memory } from "../store";
import { depthPatch } from "./patch";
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

test("projection uses depth pixel centres and never stretches across a hole or step", () => {
  const bytes = new ArrayBuffer(33);
  const view = new DataView(bytes);
  view.setUint32(0, 0x54324b46);
  view.setUint16(4, 2, true);
  view.setUint16(6, 2, true);
  [1, 1, 0.5, 0.5].forEach((v, i) => view.setFloat32(8 + i * 4, v, true));
  [2000, 2000, 2000, 3000].forEach((v, i) => view.setUint16(24 + i * 2, v, true));
  const { geometry, jpeg } = depthPatch(bytes);
  expect(geometry.index?.count).toBe(3);
  expect([...geometry.getAttribute("position").array].slice(0, 3)).toEqual([-0.5, 0.5, -2]);
  expect([...geometry.getAttribute("uv").array].slice(0, 2)).toEqual([0.25, 0.25]);
  expect(jpeg.byteLength).toBe(1);
  view.setUint16(24, 0, true);
  expect(depthPatch(bytes).geometry.index?.count).toBe(0);
  expect(() => depthPatch(bytes.slice(0, 30))).toThrow();
});

test("an obsolete decode cannot remove a newer tile or a neighbour, including on seek", async () => {
  const state = memory();
  let resume: () => void = () => undefined;
  const slow = new Promise<void>((resolve) => {
    resume = resolve;
  });
  const layer = photo({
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
