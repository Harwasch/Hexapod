import * as T from "three";
import { describe, expect, it } from "vitest";
import { provide, simulatorObjects, triangles } from "./objects";

describe("simulator objects", () => {
  it("flattens meshes into the node's as-built frame, ignoring its offset", () => {
    const node = new T.Group();
    const box = new T.Mesh(new T.BoxGeometry(1, 1, 1));
    box.position.set(2, 0, 0);
    node.add(box);
    node.position.set(10, 0, 0);
    const { positions, indices } = triangles(node);
    expect(indices.length).toBe(36);
    let min = Infinity;
    for (let i = 0; i < positions.length; i += 3) min = Math.min(min, positions[i] ?? 0);
    expect(min).toBeCloseTo(1.5);
  });

  it("is empty without a provider and stops after unregister", () => {
    expect(simulatorObjects()).toEqual([]);
    const off = provide(() => [
      {
        id: "a",
        offset: null,
        hidden: false,
        version: 1,
        positions: new Float32Array(),
        indices: new Uint32Array(),
      },
    ]);
    expect(simulatorObjects().map((o) => o.id)).toEqual(["a"]);
    off();
    expect(simulatorObjects()).toEqual([]);
  });
});
