import { expect, test } from "vitest";
import * as T from "three";
import type { Sensor } from "../room";
import { calibrated, freshness, lens, placed, select } from "./liveLens";

const cal: NonNullable<Sensor["calibration"]> = {
  version: 1,
  createdAt: "",
  quality: 1,
  method: "manual",
  registration: "registered",
  pose: [1, 2, 3, 0, 0, 0, 1],
  resolution: [640, 360],
  intrinsics: [320, 300, 287.5, 161.5],
  distortion: [-0.2, 0.02],
};

test("only subscribed bridge or enabled, stationary browser cameras qualify", () => {
  const tapo = { kind: "tapo", bridge: true, track: {} } as Sensor;
  expect(placed(tapo, false)).toBe(true);
  expect(placed({ ...tapo, track: undefined }, true)).toBe(false);
  const browser = { ...tapo, kind: "browser", bridge: false, fixed: true };
  expect(placed(browser, true)).toBe(true);
  expect(placed(browser, false)).toBe(false);
  expect(placed({ ...browser, fixed: false }, true)).toBe(false);
  expect(placed({ ...browser, kind: "phone" }, true)).toBe(false);
  expect(calibrated(cal)).toBe(true);
  expect(calibrated(null)).toBe(false);
  expect(calibrated({ ...cal, registration: "lost" })).toBe(false);
  expect(calibrated({ ...cal, registration: "drift" })).toBe(false);
  expect(calibrated({ ...cal, resolution: null })).toBe(false);
  expect(calibrated({ ...cal, intrinsics: [0, 0, 0, 0] })).toBe(false);
});

test("a repeated capture or a frozen decoder fades to zero by two seconds", () => {
  expect(freshness(2000, 2000, 2000)).toBe(1);
  expect(freshness(2000, 2000, 125)).toBe(0.5);
  expect(freshness(2000, 0, 2000)).toBe(0);
  expect(freshness(2000, 2000, 0)).toBe(0);
  expect(freshness(2000, 2000)).toBe(0);
  expect(freshness(2000, 2001, 2000)).toBe(0);
  expect(select(new Set([2, 3, 4]), [1, 2, 3, 4])).toEqual([2, 3, 4]);
  expect(select(new Set([2, 3, 4]), [1, 3, 4, 5])).toEqual([3, 4, 1]);
});

test("the depth camera shares the off-centre lens, with undistorted rays and nearest depth first", () => {
  const { camera, view, k, radial } = lens(cal);
  const p = new T.Vector3(2, 2.5, 1);
  expect(p.clone().applyMatrix4(view).toArray()).toEqual([1, 0.5, -2]);
  const clip = p.clone().project(camera);
  expect((clip.x + 1) / 2).toBeCloseTo(0.45 + 0.25 / radial.w);
  expect((1 - clip.y) / 2).toBeCloseTo(0.45 - 75 / 360 / radial.w);
  const behind = new T.Vector3(3, 3, -1).project(camera);
  expect(behind.x).toBeCloseTo(clip.x);
  expect(behind.y).toBeCloseTo(clip.y);
  expect(behind.z).toBeGreaterThan(clip.z);
  const [fx, fy, cx, cy] = k;
  const r2 = 0.5 ** 2 + 0.25 ** 2;
  const scale = 1 + r2 * (radial.x + radial.y * r2);
  expect(cx + fx * 0.5 * scale).toBeCloseTo(0.68486328125);
  expect(cy - fy * 0.25 * scale).toBeCloseTo(0.2542806);
  expect(lens({ ...cal, distortion: [-1 / 3, 0] }).radial.z).toBeCloseTo(1);
});
