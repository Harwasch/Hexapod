import { PerspectiveCamera, Vector3 } from "three";
import { expect, it } from "vitest";
import { near, overview, slide } from "./framing";

for (const [w, h] of [
  [390, 735],
  [965, 682],
] as const) {
  const compact = w < h;
  const card = compact
    ? { left: 15, right: 375, top: h - 299 }
    : { left: 262, right: 702, top: h - 268 };
  function project(view: NonNullable<ReturnType<typeof overview>>, points: Vector3[]) {
    const camera = new PerspectiveCamera(44, w / h, 0.025, view.far);
    camera.position.copy(view.eye);
    camera.lookAt(view.target);
    camera.updateMatrixWorld();
    return points.map((point) => {
      const p = point.clone().project(camera);
      return { x: ((1 + p.x) * w) / 2, y: ((1 - p.y) * h) / 2, z: p.z };
    });
  }
  const span = (values: number[]) => Math.max(...values) - Math.min(...values);
  it.each([
    [7, 5.6, 3],
    [110, 66, 9],
    [90, 90, 12],
  ] as const)("keeps %i by %i m large under the owner card at " + String(w), (x, z, y) => {
    const points = [0, x].flatMap((a) =>
      [0, z].flatMap((b) => [0, y].map((c) => new Vector3(249 + a, c, -612 + b))),
    );
    const view = overview(points, w, h, compact);
    if (!view) throw Error("No framing");
    const pixels = project(view, points);
    const inset = compact ? 119 : 71;
    for (const p of pixels) {
      expect(Math.abs(p.z)).toBeLessThan(1);
      expect(p.x).toBeGreaterThan(0);
      expect(p.x).toBeLessThan(w);
      expect(p.y).toBeGreaterThanOrEqual(inset);
      expect(p.y).toBeLessThanOrEqual(h - inset);
    }
    expect(
      Math.max(span(pixels.map((p) => p.x)) / w, span(pixels.map((p) => p.y)) / (h - 2 * inset)),
    ).toBeGreaterThan(0.85);

    // An area at the near edge, where the card is.
    const edge = [
      [0.4, 0.8],
      [0.6, 0.8],
      [0.6, 1],
      [0.4, 1],
    ].map(([a = 0, b = 0]) => new Vector3(249 + a * x, 0, -612 + b * z));
    const moved = slide(view, edge, w, h, card, compact);
    expect(moved.eye.distanceTo(moved.target)).toBeCloseTo(view.eye.distanceTo(view.target));
    for (const p of project(moved, edge)) expect(p.y).toBeLessThanOrEqual(card.top);
    // Only as large as before, never smaller.
    const size = (v: typeof view) => span(project(v, points).map((p) => p.x));
    expect(Math.abs(size(moved) / size(view) - 1)).toBeLessThan(0.02);

    // Follow: closer, from the same side, with the drone in the open above the card.
    const drone = new Vector3(249 + x / 3, 1.3, -612 + z / 2);
    const close = near(view, drone, compact);
    const direction = (v: typeof view) => v.eye.clone().sub(v.target).normalize();
    expect(direction(close).distanceTo(direction(view))).toBeLessThan(1e-9);
    expect(close.eye.distanceTo(close.target)).toBeLessThanOrEqual(
      view.eye.distanceTo(view.target) / 2,
    );
    const [pixel] = project(close, [drone]);
    expect(pixel?.x).toBeCloseTo(w / 2);
    expect(pixel?.y).toBeGreaterThan(h * 0.35);
    expect(pixel?.y).toBeLessThan(card.top - 90);

    const far = edge.map((p) => p.clone().setZ(p.z - 0.8 * z));
    expect(slide(view, far, w, h, card, compact)).toBe(view);
  });
}
