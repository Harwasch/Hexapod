import { describe, expect, it } from "vitest";
import { choose, type Model, type View } from "./choose";
import { pack, type Part } from "./fixture";
import { readIndex, type Block } from "./pack";

const MB = 2 ** 20;
/** A 16 x 16 m floor: every level halves the block and its error. */
function floor(depth: number, x = 0, z = 0, size = 16, error = 0.016): Part {
  const h = size / 2;
  return {
    box: [x, 0, z, x + size, 0.1, z + size],
    error: depth ? error : 0,
    glb: new Uint8Array(4),
    pictures: [[512, 512, "ktx2"]],
    gpuBytes: 512 * 512 * (4 / 3) + 1000,
    children: depth
      ? [
          floor(depth - 1, x, z, h, error / 2),
          floor(depth - 1, x + h, z, h, error / 2),
          floor(depth - 1, x, z + h, h, error / 2),
          floor(depth - 1, x + h, z + h, h, error / 2),
        ]
      : undefined,
  };
}
const blocks = readIndex(pack(floor(4)));
/** Sees everything with x >= `from`. */
const view = (x: number, y: number, z: number, from = -Infinity): View => ({
  eye: [x, y, z],
  planes: Number.isFinite(from) ? [[1, 0, 0, -from]] : [],
  pixels: 1000,
});
const model = (v: View, loaded: ReadonlySet<number>, all: readonly Block[] = blocks): Model => ({
  blocks: all,
  view: v,
  cost: () => MB,
  loaded: (id) => loaded.has(id),
});
const everything = new Set(blocks.map((b) => b.id));
const centre = (b: Block) => [(b.box[0] + b.box[3]) / 2, (b.box[2] + b.box[5]) / 2] as const;
const area = (ids: { id: number }[]) =>
  ids.reduce((sum, { id }) => {
    const b = blocks[id]!.box;
    return sum + (b[3] - b[0]) * (b[5] - b[2]);
  }, 0);

describe("block file", () => {
  it("reads the tree with parents first and boxes turned to Y up", () => {
    expect(blocks).toHaveLength(1 + 4 + 16 + 64 + 256);
    expect(blocks[0]!.box).toEqual([0, 0, 0, 16, 0.1, 16]);
    const box: Part["box"] = [1, 2, 3, 5, 7, 11];
    expect(readIndex(pack({ box, error: 0, glb: new Uint8Array(4) }))[0]!.box).toEqual(box);
    for (const b of blocks) expect(b.parent).toBeLessThan(b.id);
    expect(blocks[0]!.geometry).toBeCloseTo(1000, 3);
  });
  it("refuses anything else", () => {
    expect(() => readIndex(new ArrayBuffer(40))).toThrow("Not a block file");
    expect(() => readIndex(pack(floor(1)).slice(0, 60))).toThrow("cut short");
  });
});

describe("choosing blocks", () => {
  it("starts with the coarse whole, then the part nearest the eye", () => {
    const { want, draw } = choose([model(view(1, 1, 1), new Set())], 1000 * MB, 1);
    expect(want[0]).toEqual({ model: 0, id: 0 });
    expect(draw).toEqual([]);
    const first = blocks[want[1]!.id]!;
    expect(centre(first)).toEqual([4, 4]);
    const seen = new Set<number>();
    for (const { id } of want) {
      const { parent } = blocks[id]!;
      if (parent >= 0) expect(seen).toContain(parent);
      seen.add(id);
    }
  });
  it("is sharper near than far, and lets no visible error through", () => {
    const v = view(1, 0.5, 1);
    const { draw, held } = choose([model(v, everything)], 1000 * MB, 1);
    expect(held).toBe(0);
    const near = draw.find(({ id }) => blocks[id]!.box[0] === 0 && blocks[id]!.box[2] === 0)!;
    const far = draw.find(({ id }) => blocks[id]!.box[3] === 16 && blocks[id]!.box[5] === 16)!;
    expect(blocks[near.id]!.error).toBeLessThan(blocks[far.id]!.error);
  });
  it("never goes over the room, and says what it held back", () => {
    const all = choose([model(view(1, 0.5, 1), everything)], 1000 * MB, 1).want.length;
    expect(all).toBeGreaterThan(47);
    for (const room of [1, 5, 9, 20, 47, all - 1]) {
      const { want, held } = choose([model(view(1, 0.5, 1), everything)], room * MB, 1);
      expect(want.length).toBeLessThanOrEqual(room);
      expect(held).toBeGreaterThan(1);
    }
    // Two scans of a place share it.
    const two = choose(
      [model(view(1, 0.5, 1), everything), model(view(1, 0.5, 1), everything)],
      20 * MB,
      1,
    );
    expect(two.want.length).toBeLessThanOrEqual(20);
  });
  it("covers the whole model exactly once, whatever has arrived", () => {
    let seed = 7;
    const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    for (let round = 0; round < 200; round++) {
      // Parents are read first and dropped last.
      const loaded = new Set([0]);
      for (const b of blocks) if (loaded.has(b.parent) && random() < 0.7) loaded.add(b.id);
      const v = view(random() * 16, 0.3 + random() * 2, random() * 16, random() * 8);
      const { draw } = choose([model(v, loaded)], random() * 200 * MB, 1);
      expect(area(draw)).toBeCloseTo(256, 6);
      for (const { id } of draw) {
        expect(loaded).toContain(id);
        for (let up = blocks[id]!.parent; up >= 0; up = blocks[up]!.parent)
          expect(draw.some((d) => d.id === up)).toBe(false);
      }
    }
  });
  it("reads what is in sight before what is behind", () => {
    const { want } = choose([model(view(8, 1, 8, 8), new Set())], 40 * MB, 1);
    const level = want.map(({ id }) => blocks[id]!).filter((b) => b.box[3] - b.box[0] === 4);
    expect(level[0]!.box[3]).toBeGreaterThanOrEqual(8);
    const front = level.filter((b) => b.box[0] >= 8).length;
    expect(front).toBeGreaterThanOrEqual(level.length / 2);
  });
  it("does not swap parts back and forth for a small step", () => {
    const loaded = new Set<number>();
    const load = (x: number) => {
      const { want } = choose([model(view(x, 1, 8), loaded)], 21 * MB, 1);
      const before = new Set(loaded);
      loaded.clear();
      for (const { id } of want) loaded.add(id);
      return want.filter(({ id }) => !before.has(id)).length;
    };
    load(7.9);
    let changes = 0;
    for (let i = 0; i < 20; i++) changes += load(i % 2 ? 7.9 : 8.1);
    expect(changes).toBe(0);
  });
  it("shows the parent at once when its parts are no longer wanted", () => {
    const { draw } = choose([model(view(0, 400, 0), everything)], 1000 * MB, 1);
    expect(draw).toEqual([{ model: 0, id: 0 }]);
  });
});
