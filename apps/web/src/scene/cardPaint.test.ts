import * as T from "three";
import { expect, test } from "vitest";
import { readable, selectPhotos, samplePixel, balance } from "./cardPaint";
import { viewOf } from "./layers/projector";

test("a model needs direct colour on at least a third of the surface and visible contrast", () => {
  expect(readable(1 / 3, 18)).toBe(true);
  expect(readable(0.32, 80)).toBe(false);
  expect(readable(0.95, 10)).toBe(false);
  expect(readable(0, 0)).toBe(false);
});

test("choose complementary views, never more than six", () => {
  const rows = Array.from({ length: 20 }, (_, i) => ({
    id: String(i),
    version: i,
    pose: [i < 19 ? 0 : 4, 0, 0, 0, 0, 0, 1],
  }));
  const points = [new T.Vector3(0, 0, -1), new T.Vector3(4, 0, -1)];
  const chosen = selectPhotos(rows, points);
  expect(chosen.map((r) => r.version)).toEqual([0, 19]);
  expect(
    selectPhotos(
      rows.map((r, i) => ({ ...r, pose: [i, 0, 0, 0, 0, 0, 1] })),
      rows.map((_, i) => new T.Vector3(i, 0, -1)),
    ),
  ).toHaveLength(6);
});

test("sample the turned JPEG only where sensor depth agrees with the mesh", () => {
  const photo = {
    ...viewOf([0, 0, 0, 0, 0, 0, 1]),
    k: [1, 1, 0.5, 0.5] as [number, number, number, number],
    w: 2,
    h: 1,
    depth: new Float32Array([1, 0]),
    turn: 90,
    width: 1,
    height: 2,
    pixels: new Uint8ClampedArray([1, 2, 3, 255, 4, 5, 6, 255]),
  };
  expect(samplePixel(photo, new T.Vector3(-0.25, 0, -1))).toBe(0);
  expect(samplePixel(photo, new T.Vector3(-0.25, 0, -2))).toBe(-1);
  expect(samplePixel(photo, new T.Vector3(0.25, 0, -1))).toBe(-1);
  expect(samplePixel({ ...photo, turn: 270 }, new T.Vector3(-0.25, 0, -1))).toBe(4);
});

test("balance only when bright areas show a cast, preserving white and black", () => {
  const neutral = new Uint8ClampedArray([225, 220, 220, 255, 156, 124, 92, 255]);
  const original = neutral.slice();
  balance([neutral]);
  expect(neutral).toEqual(original);
  const warm = new Uint8ClampedArray([255, 224, 140, 255, 255, 255, 255, 255, 0, 0, 0, 255]);
  balance([warm]);
  expect(warm[2]).toBeGreaterThan(140);
  expect(warm[2]).toBeLessThan(180);
  expect([...warm.slice(4)]).toEqual([255, 255, 255, 255, 0, 0, 0, 255]);
});
