import * as T from "three";
import { expect, test } from "vitest";
import { pieces, corner, openRoof, coherent } from "./cardFrame";
import type { Room } from "./cutaway";

/** A flat square of side `size` metres at `x`, as triangles. */
function square(size: number, x = 0, y = 0) {
  const g = new T.PlaneGeometry(size, size, 8, 8)
    .rotateX(-Math.PI / 2)
    .translate(x, y, 0)
    .toNonIndexed();
  return { corners: g.getAttribute("position").array as Float32Array };
}

test("the room and the furniture in it stay; crumbs around it go", () => {
  const joined = square(4);
  const chair = square(0.4, 0.5, 0);
  const far = square(0.3, -5);
  const annex = square(2, 3.5);
  const [room, inside, crumb, second] = pieces([joined, chair, far, annex]);
  expect(room!.every(Boolean)).toBe(true);
  expect(inside!.every(Boolean)).toBe(true);
  expect(crumb!.some(Boolean)).toBe(false);
  expect(second!.every(Boolean)).toBe(true);
});

const walls = (): T.Vector3[] => {
  const points: T.Vector3[] = [];
  for (let a = -2; a <= 2; a += 0.25)
    for (let h = 0; h <= 2.4; h += 0.3) {
      points.push(new T.Vector3(a, h, -2), new T.Vector3(-2, h, a));
      points.push(new T.Vector3(a, 0, h - 1));
    }
  return points;
};
const room: Room = {
  floor: 0,
  ceiling: null,
  walls: [
    { n: [0, 1], d: -2 },
    { n: [1, 0], d: -2 },
  ],
};

test("a half-scanned room is seen from the side that has no walls", () => {
  const { direction, shown } = corner(walls(), room);
  expect(direction.x).toBeGreaterThan(0);
  expect(direction.z).toBeGreaterThan(0);
  expect(Math.asin(direction.y)).toBeCloseTo(0.44);
  expect(Math.atan2(direction.x, direction.z)).toBeCloseTo(0.66);
  expect(shown).toHaveLength(walls().length);
});

test("a detached patch big enough to look like furniture cannot shrink the room", () => {
  const [room, island] = pieces([square(6, 21, 5), square(2, -5, 14)]);
  expect(room!.every(Boolean)).toBe(true);
  expect(island!.some(Boolean)).toBe(false);
});

test("a short partial room loses the overhead slab even without a floor or walls, but keeps a desk", () => {
  const box = new T.Box3(new T.Vector3(-2, 0, -1), new T.Vector3(2, 1.4, 1));
  const scan = { floor: 0, ceiling: 1.39, walls: [] };
  expect(openRoof(scan, box, [0.2])).toBe(true);
  const desk = { floor: 0, ceiling: 1.39, walls: [] };
  expect(openRoof(desk, box, [1.6])).toBe(false);
  expect(desk.ceiling).toBeNull();
  const direction = corner([box.min, box.max], scan, true).direction;
  expect(Math.abs(direction.z)).toBeGreaterThan(Math.abs(direction.x));
});

test("a connected silhouette can have holes, but isolated fragments should yield to a photo", () => {
  function mask(lines: string[]) {
    const pixels = lines.join("");
    const data = new Uint8ClampedArray(pixels.length * 4);
    for (let i = 0; i < pixels.length; i++) data[i * 4 + 3] = pixels[i] === "#" ? 255 : 80;
    return coherent(data, lines[0]!.length);
  }
  expect(mask(["####..#", "#..#...", "####..."])).toBe(true);
  expect(mask(["##..##.", "##..##.", ".......", "..##..."])).toBe(false);
  expect(mask(["....##", "##...."])).toBe(false);
});
