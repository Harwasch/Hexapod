import * as T from "three";
import { expect, test } from "vitest";
import { pieces } from "./miniature";
import { corner, frame, sample } from "./viewpoint";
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
  const annex = square(2, 6);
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
  expect(shown).toHaveLength(walls().length);
});

test.each([0.6, 1.8])("an opened place fits the clear part of a %f view", (aspect) => {
  const { direction, shown } = corner(walls(), room);
  const camera = new T.PerspectiveCamera(44, aspect, 0.02, 150);
  const { eye, target } = frame(shown, direction, camera, { top: 60, bottom: 90, height: 600 });
  camera.position.copy(eye);
  camera.lookAt(target);
  camera.updateMatrixWorld();
  const seen = new T.Box3().setFromPoints(shown.map((p) => p.clone().project(camera)));
  expect(seen.min.x).toBeGreaterThan(-1);
  expect(seen.max.x).toBeLessThan(1);
  expect(seen.max.y).toBeLessThan(1 - (2 * 60) / 600 + 0.05);
  expect(seen.min.y).toBeGreaterThan(-1 + (2 * 90) / 600 - 0.05);
  // And it fills it, one way or the other.
  expect(Math.max(seen.max.x - seen.min.x, (seen.max.y - seen.min.y) / 0.75)).toBeGreaterThan(1.4);
});

test("sampling keeps the world position of a posed surface", () => {
  const [p] = sample([{ position: [1, 2, 3], matrix: new T.Matrix4().makeTranslation(1, 0, 0) }]);
  expect(p!.toArray()).toEqual([2, 2, 3]);
});
