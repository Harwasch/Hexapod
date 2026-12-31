import { PerspectiveCamera, Vector3 } from "three";
import { expect, it } from "vitest";
import { overview } from "./framing";

for (const [w, h] of [
  [390, 735],
  [965, 682],
] as const) {
  it.each([
    [7, 5.6, 3],
    [110, 66, 9],
    [90, 90, 12],
  ] as const)("fits %i by %i m over the owner card at " + String(w), (x, z, y) => {
    const points = [0, x].flatMap((a) =>
      [0, z].flatMap((b) => [0, y].map((c) => new Vector3(249 + a, c, -612 + b))),
    );
    const view = overview(points, w, h, true, w < h);
    if (!view) throw Error("No framing");
    const camera = new PerspectiveCamera(44, w / h, 0.025, view.far);
    camera.position.copy(view.eye);
    camera.lookAt(view.target);
    camera.updateMatrixWorld();
    const pixels = points.map((point) => point.project(camera));
    for (const p of pixels) {
      expect(Math.abs(p.z)).toBeLessThan(1);
      expect(Math.abs(p.x)).toBeLessThan(1);
      expect(((1 - p.y) * h) / 2).toBeGreaterThanOrEqual(w < h ? 119 : 71);
      expect(((1 + p.y) * h) / 2).toBeGreaterThanOrEqual(w < h ? 298 : 223);
    }
    const span = (axis: "x" | "y") =>
      Math.max(...pixels.map((p) => p[axis])) - Math.min(...pixels.map((p) => p[axis]));
    expect(
      Math.max(span("x") / 2, (span("y") * h) / (2 * (h - (w < h ? 419 : 296)))),
    ).toBeGreaterThan(0.85);
  });
}
