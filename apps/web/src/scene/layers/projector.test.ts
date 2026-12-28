import { expect, test } from "vitest";
import * as T from "three";
import {
  choose,
  column,
  density,
  laplacian,
  samples,
  sharpWeight,
  split,
  viewOf,
  type Photo,
} from "./projector";

/** A camera at (x, y, z) looking down -Z, 90° field of view. */
function photo(id: string, position: number[], options: Partial<Photo> = {}): Photo {
  return {
    id,
    version: 1,
    ...viewOf([...position, 0, 0, 0, 1]),
    k: [0.5, 0.5, 0.5, 0.5],
    pixels: 640,
    depth: { w: 1, h: 1, data: new Float32Array([0]) },
    sharp: 1,
    ...options,
  };
}
/** A wall at z = -2 facing +Z, `n` × `n` triangles pairs over x, y in [-w, w]. */
function wall(w = 0.5, n = 4) {
  const values: number[] = [];
  const indices: number[] = [];
  for (let j = 0; j <= n; j++)
    for (let i = 0; i <= n; i++) values.push(-w + (2 * w * i) / n, -w + (2 * w * j) / n, -2);
  for (let j = 0; j < n; j++)
    for (let i = 0; i < n; i++) {
      const p = j * (n + 1) + i;
      indices.push(p, p + 1, p + n + 1, p + 1, p + n + 2, p + n + 1);
    }
  const geometry = new T.BufferGeometry();
  geometry.setAttribute("position", new T.Float32BufferAttribute(values, 3));
  geometry.setIndex(indices);
  return geometry;
}
const p = new T.Vector3(0, 0, -2);
const facing = new T.Vector3(0, 0, 1);

test("detail is pixels per metre, less at a slant and nothing behind, outside or occluded", () => {
  const near = photo("near", [0, 0, 0]);
  expect(density(near, p, facing)).toBeCloseTo((0.5 * 640) / 2);
  expect(density(photo("far", [0, 0, 2]), p, facing)).toBeCloseTo((0.5 * 640) / 4);
  const slant = new T.Vector3(1, 0, 1).normalize();
  expect(density(near, p, slant)).toBeCloseTo(((0.5 * 640) / 2) * Math.SQRT1_2);
  expect(density(photo("behind", [0, 0, -4]), p, facing)).toBe(0);
  expect(density(near, new T.Vector3(5, 0, -2), facing)).toBe(0);
  // The photo's own LiDAR saw a surface 1 m away: the wall behind it is hidden.
  const blocked = photo("blocked", [0, 0, 0], {
    depth: { w: 1, h: 1, data: new Float32Array([1]) },
  });
  expect(density(blocked, p, facing)).toBe(0);
  // Its own surface (a few cm in front of LiDAR depth) still counts.
  const own = photo("own", [0, 0, 0], { depth: { w: 1, h: 1, data: new Float32Array([2.03]) } });
  expect(density(own, p, facing)).toBeGreaterThan(0);
  // A blurred photo weighs less.
  expect(density(photo("blur", [0, 0, 0], { sharp: 0.5 }), p, facing)).toBeCloseTo(80);
});

test("each surface keeps its sharpest, nearest photo; a coarser one never replaces it", () => {
  const s = samples(wall());
  const near = column(photo("near", [0, 0, 0]), s)!;
  const far = column(photo("far", [0, 0, 3]), s)!;
  const thumb = column(photo("thumb", [0, 0, 0], { pixels: 160 }), s)!;
  // Whatever the arrival order, the far and small copies add nothing.
  for (const order of [
    [
      ["far", far],
      ["near", near],
      ["thumb", thumb],
    ],
    [
      ["near", near],
      ["thumb", thumb],
      ["far", far],
    ],
  ] as [string, Float32Array][][])
    expect(choose(new Map(order), 6)).toEqual(["near"]);
  // A far photo is still picked for the part the near one does not see.
  const left = column(photo("left", [-0.4, 0, 0], { k: [2, 2, 0.5, 0.5] }), s)!;
  const wide = column(photo("wide", [0, 0, 3]), s)!;
  const picked = choose(
    new Map([
      ["left", left],
      ["wide", wide],
    ]),
    6,
  );
  expect(picked.toSorted()).toEqual(["left", "wide"]);
  // Bounded: at most k photos per cell.
  const many = new Map(
    Array.from({ length: 10 }, (_, i) => [
      String(i),
      column(photo(String(i), [-0.45 + i * 0.1, 0, -1.6], { k: [4, 4, 0.5, 0.5] }), s) ??
        new Float32Array(s.points.length / 3),
    ]),
  );
  expect(choose(many, 6).length).toBeLessThanOrEqual(6);
});

test("a photo on show gives way only to one that is clearly better there", () => {
  const n = 8;
  const flat = (v: number) => new Float32Array(n).fill(v);
  const columns = new Map([
    ["shown", flat(100)],
    ["alike", flat(115)],
  ]);
  expect(choose(columns, 6)).toEqual(["alike"]);
  expect(choose(columns, 6, new Set(["shown"]))).toEqual(["shown"]);
  columns.set("closer", flat(200));
  expect(choose(columns, 6, new Set(["shown"]))[0]).toBe("closer");
});

test("sharpness: a blurred image has less Laplacian variance and weighs less", () => {
  const w = 32,
    h = 32;
  const sharp = Array.from({ length: w * h }, (_, i) =>
    (((i % w) >> 2) + ((i / w) >> 2)) % 2 ? 255 : 0,
  );
  const blurred = sharp.map((_, i) => {
    let sum = 0;
    for (let d = -2; d <= 2; d++) sum += sharp[Math.min(w * h - 1, Math.max(0, i + d))] ?? 0;
    return sum / 5;
  });
  expect(laplacian(blurred, w, h)).toBeLessThan(laplacian(sharp, w, h) / 2);
  expect(sharpWeight(400, 400)).toBe(1);
  expect(sharpWeight(100, 400)).toBeCloseTo(0.5);
  expect(sharpWeight(0, 400)).toBe(0.3);
});

test("a whole-place level is cut into metre cells, so a few photos cover each", () => {
  expect(split(wall(0.5))).toHaveLength(1);
  const big = split(wall(3, 12));
  expect(big.length).toBeGreaterThan(4);
  const total = big.reduce((n, g) => n + (g.index?.count ?? 0), 0);
  expect(total).toBe(12 * 12 * 6);
  for (const g of big) {
    g.computeBoundingBox();
    const size = g.boundingBox!.getSize(new T.Vector3());
    expect(Math.max(size.x, size.y)).toBeLessThanOrEqual(1.2 + 0.5 + 1e-6);
  }
});
