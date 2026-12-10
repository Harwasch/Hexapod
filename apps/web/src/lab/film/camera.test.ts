import { describe, expect, it } from "vitest";

import { coverCrop, type FilmData, pickCrop, View } from "./camera";

function data(pos: number[], look: number[], fov: number): FilmData {
  const cam = { pos, look, fov: [fov] };
  return {
    version: 1,
    fps: 24,
    frames: 1,
    chapters: [],
    cameras: { wide: cam, tall: cam },
    robot: [0, 0, 0],
    pulled: [0],
    acres: [0],
    reveal: [0],
    pins: [],
    rows: [],
  };
}

describe("projection with the frame's camera", () => {
  const film = data([0, -10, 0], [0, 0, 0], 60);
  const view = new View().set(film, "wide", 0, 16 / 9);
  const p = { x: 0, y: 0, depth: 0 };

  it("puts the look-at point at the centre", () => {
    expect(view.project(0, 0, 0, p)).toBe(true);
    expect(p.x).toBeCloseTo(0.5, 9);
    expect(p.y).toBeCloseTo(0.5, 9);
    expect(p.depth).toBeCloseTo(10, 9);
  });

  it("puts a point on the vertical fov's edge at the top (Z up), right of centre to +x", () => {
    view.project(0, 0, 10 * Math.tan(Math.PI / 6), p);
    expect(p.y).toBeCloseTo(0, 9);
    view.project(1, 0, 0, p);
    expect(p.x).toBeGreaterThan(0.5);
  });

  it("drops points behind the camera", () => {
    expect(view.project(0, -20, 0, p)).toBe(false);
  });
});

describe("cover-fit crop", () => {
  it("picks the crop by the screen's shape", () => {
    expect(pickCrop(1440, 900)).toBe("wide");
    expect(pickCrop(390, 844)).toBe("tall");
  });

  it("centres without a focus and keeps the frame's shape", () => {
    const r = coverCrop(9 / 16, 390 / 844, null);
    expect(r.h).toBe(1);
    expect(r.w).toBeCloseTo(390 / 844 / (9 / 16), 9);
    expect(r.x).toBeCloseTo((1 - r.w) / 2, 9);
  });

  it("slides to keep the robot in view, within the frame", () => {
    const left = coverCrop(16 / 9, 4 / 3, { x: 0.05, y: 0.5 });
    expect(left.x).toBe(0);
    const right = coverCrop(16 / 9, 4 / 3, { x: 0.9, y: 0.5 });
    // As far as the frame goes: its right edge, with the robot inside.
    expect(right.x + right.w).toBeCloseTo(1, 9);
    expect(0.9).toBeGreaterThan(right.x);
    const near = coverCrop(16 / 9, 4 / 3, { x: 0.7, y: 0.5 });
    // Inside the frame's range: the robot at least the margin from the visible edge.
    expect(near.x + near.w * (1 - 0.18)).toBeGreaterThanOrEqual(0.7 - 1e-9);
    const middle = coverCrop(16 / 9, 4 / 3, { x: 0.5, y: 0.5 });
    expect(middle.x).toBeCloseTo((1 - middle.w) / 2, 9);
  });
});
