import { describe, expect, it } from "vitest";
import xml from "./fixtures/room.mjcf.xml?raw";
import fixture from "./fixtures/room.json";
import { quatToPhysics, quatToScene, rotate, toPhysics, toScene } from "./frame";
import { partsFromTriangles, physicsPose, toMjcf, withSandbox, type Manifest } from "./manifest";

const room = fixture as Manifest;

describe("scene frame <-> physics frame", () => {
  it("maps Y up to Z up and back", () => {
    expect(toPhysics([1, 2, 3])).toEqual([1, -3, 2]);
    expect(toScene(toPhysics([1, 2, 3]))).toEqual([1, 2, 3]);
  });

  it("turns a quarter turn about scene up into one about physics up", () => {
    const s = Math.SQRT1_2;
    const q = quatToPhysics([0, s, 0, s]); // +90 deg about scene +Y
    const v = rotate(q, [1, 0, 0]); // physics +X (scene +X) goes to scene -Z = physics +Y
    expect(v[0]).toBeCloseTo(0);
    expect(v[1]).toBeCloseTo(1);
    expect(v[2]).toBeCloseTo(0);
    quatToScene(q).forEach((x, i) => expect(x).toBeCloseTo([0, s, 0, s][i] ?? NaN));
  });
});

describe("manifest to MJCF", () => {
  it("writes the same XML as the Python converter", () => {
    const out = toMjcf(room, {
      poses: new Map([["crate-1", { pos: [0.5, 0.1, -0.2], quat: [0.9238795, 0, 0.3826834, 0] }]]),
      hidden: new Set(["table-1"]),
    });
    expect(out).toBe(xml);
  });

  it("applies sandbox offsets about the scene origin", () => {
    const p = physicsPose([1, 2, 3, 0, 0, 0, 1]);
    expect(p.pos).toEqual([1, -3, 2]);
    expect(p.quat.map((x) => Math.round(x * 1e9) / 1e9)).toEqual([1, 0, 0, 0]);
  });

  it("rebuilds an object whose version moved on, from its separate pieces", () => {
    // Two 10 cm cubes 30 cm apart, scene frame, sharing no vertex.
    const cube = (cx: number) =>
      [0, 1].flatMap((a) =>
        [0, 1].flatMap((b) => [0, 1].flatMap((c) => [cx + a * 0.1, b * 0.1, c * 0.1])),
      );
    const positions = new Float32Array([...cube(0), ...cube(0.3)]);
    const tri = [0, 1, 2, 1, 3, 2, 4, 5, 6, 5, 7, 6, 0, 4, 1, 2, 6, 3];
    const indices = new Uint32Array([...tri, ...tri.map((i) => i + 8)]);
    expect(partsFromTriangles(positions, indices)).toHaveLength(2);
    const { manifest } = withSandbox(room, [
      { id: "table-1", offset: null, hidden: false, version: 2, positions, indices },
    ]);
    const table = manifest.objects.find((o) => o.id === "table-1")!;
    expect(table.approximate).toBe(true);
    expect(table.parts).toHaveLength(2);
    expect(table.mass).toBe(20);
  });

  it("keeps the converter's parts while the version matches", () => {
    const { manifest, hidden } = withSandbox(room, [
      {
        id: "table-1",
        offset: null,
        hidden: true,
        version: 1,
        positions: new Float32Array(),
        indices: new Uint32Array(),
      },
    ]);
    expect(manifest.objects.find((o) => o.id === "table-1")!.approximate).toBeUndefined();
    expect(hidden.has("table-1")).toBe(true);
  });
});
