import { expect, test } from "vitest";
import { Box3, Vector3, MeshStandardMaterial, ShaderLib, type WebGLRenderer } from "three";
import { cutaway, fit, hidden, regions, type Surface } from "./cutaway";

const v = (x: number, y: number, z: number) => new Vector3(x, y, z);

/** A grid of quads on a plane, wound so the normal is `a` x `b`. */
function quad(origin: Vector3, a: Vector3, b: Vector3, steps = 8): Surface {
  const position: number[] = [];
  const index: number[] = [];
  for (let i = 0; i <= steps; i++)
    for (let j = 0; j <= steps; j++) {
      const p = origin
        .clone()
        .addScaledVector(a, i / steps)
        .addScaledVector(b, j / steps);
      position.push(p.x, p.y, p.z);
    }
  const at = (i: number, j: number) => i * (steps + 1) + j;
  for (let i = 0; i < steps; i++)
    for (let j = 0; j < steps; j++)
      index.push(
        at(i, j),
        at(i + 1, j),
        at(i + 1, j + 1),
        at(i, j),
        at(i + 1, j + 1),
        at(i, j + 1),
      );
  return { position, index };
}

// One corner of a room, scanned from inside, as in the Office place: a wall at
// z = 3 facing -z, a wall at x = 2 facing -x, a ceiling at y = 1.4 facing down,
// a desk top at y = 0.3 facing up, and no floor.
const corner = [
  quad(v(-1, -1.2, 3), v(0, 2.6, 0), v(3, 0, 0)),
  quad(v(2, -1.2, 0), v(0, 0, 3), v(0, 2.6, 0)),
  quad(v(-1, 1.4, 0), v(3, 0, 0), v(0, 0, 3)),
  quad(v(0, 0.3, 1), v(0, 0, 0.6), v(1, 0, 0)),
];
const box = new Box3(v(-1, -1.6, 0), v(2, 1.5, 3));

test("a partial scan gives the walls it saw, its ceiling and no floor", () => {
  const room = fit(corner, box);
  expect(room.ceiling).toBeCloseTo(1.4, 1);
  // The desk top is no floor, so the box stands in.
  expect(room.floor).toBe(-1.6);
  expect(room.walls).toHaveLength(2);
  const byAxis = room.walls.map((w) => [Math.round(w.n[0]) + 0, Math.round(w.n[1]) + 0, w.d]);
  expect(byAxis).toEqual(
    expect.arrayContaining([
      [0, -1, expect.closeTo(-3, 1)],
      [-1, 0, expect.closeTo(-2, 1)],
    ]),
  );
});

test("walls the camera is outside of and the ceiling are cut; the rest stays", () => {
  const room = fit(corner, box);
  const outside = v(6, 6, 8);
  // Both walls face this camera.
  expect(hidden(v(0.5, 0, 2.95), outside, room)).toBe(true);
  expect(hidden(v(1.95, 0, 1.5), outside, room)).toBe(true);
  // The ceiling goes, the desk and the room's middle stay.
  expect(hidden(v(0.5, 1.39, 1), outside, room)).toBe(true);
  expect(hidden(v(0.5, 0.3, 1.3), outside, room)).toBe(false);
  // The skirting stays.
  expect(hidden(v(0.5, -1.55, 2.95), outside, room)).toBe(false);
  // From inside the corner no wall faces the camera, so both stay.
  const inside = v(0.5, 0.5, 1);
  expect(hidden(v(0.5, 0, 2.95), inside, room)).toBe(false);
  expect(hidden(v(1.95, 0, 1.5), inside, room)).toBe(false);
  // Nor is the ceiling between this camera and the room.
  expect(hidden(v(0.5, 1.39, 1), inside, room)).toBe(false);
  // Behind one wall only: that one goes.
  const behind = v(0.5, 0.5, 6);
  expect(hidden(v(0.5, 0, 2.95), behind, room)).toBe(true);
  expect(hidden(v(1.95, 0, 1.5), behind, room)).toBe(false);
});

test("empty, sub-threshold and floor-only scans never clip bounding planes", () => {
  const eye = v(6, 6, 8);
  const cut = cutaway();
  for (const surfaces of [
    [],
    [quad(v(0, 0, 0), v(0, 0.1, 0), v(0.1, 0, 0))],
    [quad(v(0, 0, 0), v(0, 0, 4), v(4, 0, 0))],
  ]) {
    const room = fit(surfaces, box);
    expect(room.walls).toEqual([]);
    expect(regions(room, eye)).toEqual([]);
    expect(hidden(v(2, 1.45, 3), eye, room)).toBe(false);
    cut.update(true, eye, room);
    expect(cut.on).toBe(false);
  }
});

test("the ceiling band clips geometry only after the eye crosses the plane", () => {
  const room = fit(corner, box);
  for (const y of [1.2, 1.41]) {
    const eye = v(0, y, 1);
    expect(hidden(v(0, 1.39, 1), eye, room)).toBe(y > 1.4);
    expect(regions(room, eye)).toHaveLength(y > 1.4 ? 1 : 0);
  }
});

test("opposing walls face inward even when wound alike or reduced to a single quad", () => {
  const walls = [-2, 2].map((z) => quad(v(-2, 0, z), v(4, 0, 0), v(0, 2.5, 0), 1));
  const room = fit(walls, box);
  expect(room.walls).toHaveLength(2);
  for (const z of [-6, 6]) {
    const eye = v(0, 4, z);
    expect(hidden(v(0, 2.4, Math.sign(z) * 2), eye, room)).toBe(true);
    expect(hidden(v(0, 2.4, -Math.sign(z) * 2), eye, room)).toBe(false);
    expect(hidden(v(0, 1, 0), eye, room)).toBe(false);
    expect(regions(room, eye)).toHaveLength(1);
  }
});

test("splat boxes match the shader rule", () => {
  const room = fit(corner, box);
  const eye = v(6, 6, 8);
  const boxes = regions(room, eye);
  expect(boxes).toHaveLength(3);
  const inside = (p: Vector3) =>
    boxes.some(({ center, yaw, half }) => {
      const d = p.clone().sub(center);
      const c = Math.cos(yaw),
        s = Math.sin(yaw);
      // Local x is the world direction (cos yaw, 0, -sin yaw).
      const x = d.x * c - d.z * s,
        z = d.x * s + d.z * c;
      return Math.abs(x) < half && Math.abs(d.y) < half && Math.abs(z) < half;
    });
  for (const p of [
    v(0.5, 0, 2.95),
    v(1.95, 0, 1.5),
    v(0.5, 1.39, 1),
    v(0.5, 0.3, 1.3),
    v(0.5, -1.55, 2.95),
  ])
    expect(inside(p)).toBe(hidden(p, eye, room));
});

test("listeners hear only changes of the cut", () => {
  const cut = cutaway();
  const room = fit(corner, box);
  const heard: (number | null)[] = [];
  cut.listen((r, eye) => heard.push(r ? regions(r, eye).length : null));
  cut.update(true, v(6, 6, 8), room);
  cut.update(true, v(6.5, 6, 8), room);
  cut.update(true, v(0.5, 0.5, 1), room);
  cut.update(false, v(0.5, 0.5, 1), room);
  expect(heard).toEqual([3, 0, null]);
  expect(cut.uniforms.cutOn.value).toBe(0);
});

test("from any orbit angle the walls between camera and room go, and follow the camera", () => {
  const room = fit(corner, box);
  const centre = v(0.5, 0, 1.5);
  const near = { z: v(0.5, 0, 2.95), x: v(1.95, 0, 1.5) };
  for (let deg = 0; deg < 360; deg += 15) {
    const a = (deg * Math.PI) / 180;
    const eye = v(0.5 + 8 * Math.sin(a), 6, 1.5 + 8 * Math.cos(a));
    // The ceiling goes from above; the middle of the room never does.
    expect(hidden(v(0.5, 1.39, 1), eye, room)).toBe(true);
    expect(hidden(centre, eye, room)).toBe(false);
    // A wall goes exactly when the camera is beyond it.
    expect(hidden(near.z, eye, room)).toBe(eye.z > 3);
    expect(hidden(near.x, eye, room)).toBe(eye.x > 2);
  }
});

test("Three surface, line and point programs share the cut in world coordinates", () => {
  const cut = cutaway();
  const material = new MeshStandardMaterial();
  cut.apply(material);
  for (const program of [
    ShaderLib.basic,
    ShaderLib.standard,
    ShaderLib.physical,
    ShaderLib.points,
  ]) {
    const shader = { ...program, uniforms: {} } as Parameters<typeof material.onBeforeCompile>[0];
    material.onBeforeCompile(shader, {} as WebGLRenderer);
    expect(shader.uniforms.cutOn).toBe(cut.uniforms.cutOn);
    expect(shader.vertexShader).toContain("instanceMatrix");
    expect(shader.vertexShader).toContain("vCutWorld =");
    expect(shader.fragmentShader).toContain("if (cutOn > 0.5");
  }
});
