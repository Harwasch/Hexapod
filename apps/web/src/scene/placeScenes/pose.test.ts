import * as T from "three";
import { expect, test } from "vitest";
import {
  anchorScan,
  between,
  ease,
  groundOf,
  matrixOf,
  moveTo,
  movesOf,
  poseBody,
  poseKey,
  sensorOf,
  turned,
  dragged,
  wrap,
  yawOf,
  type Scan,
} from "./pose";

const turn = (deg: number) => {
  const q = new T.Quaternion().setFromAxisAngle(new T.Vector3(0, 1, 0), (deg * Math.PI) / 180);
  return [q.x, q.y, q.z, q.w];
};

test("yaw reads a turn about +Y as the server does (sin t at R02, cos t at R22)", () => {
  expect(yawOf([0, 0, 0, ...turn(30)])).toBeCloseTo(Math.PI / 6);
  expect(yawOf([0, 0, 0, ...turn(-120)])).toBeCloseTo((-2 * Math.PI) / 3);
  expect(yawOf([0, 0, 0, 0, 0, 0, 1])).toBe(0);
  // Yaw t sends +Z to (sin t, 0, cos t).
  const z = new T.Vector3(0, 0, 1).applyMatrix4(matrixOf([0, 0, 0, ...turn(90)]));
  expect(z.x).toBeCloseTo(1);
});

test("the anchor is the first started scan, ties broken by id", () => {
  const scan = (id: string, startedAt: string) => ({ id, startedAt }) as Scan;
  const a = scan("b", "2026-12-01T10:00:00Z");
  const b = scan("a", "2026-12-01T10:00:00Z");
  const c = scan("0", "2026-12-01T11:00:00Z");
  expect(anchorScan([c, a, b])).toBe(b);
  expect(anchorScan([])).toBeUndefined();
});

test("a set moves the anchor origin onto the target and keeps the rest rigid", () => {
  const origin = [1, 0.4, 2, ...turn(20)];
  const target = { x: -3, y: 0.4, z: 5, yaw: Math.PI / 2 };
  const move = moveTo(origin, target);
  const moved = matrixOf(origin).premultiply(move);
  const g = groundOf(poseFrom(moved));
  expect(g.x).toBeCloseTo(-3);
  expect(g.z).toBeCloseTo(5);
  expect(g.y).toBeCloseTo(0.4);
  expect(g.yaw).toBeCloseTo(Math.PI / 2);
  // A point one metre ahead of the origin stays one metre ahead of it.
  const ahead = new T.Vector3(0, 0, 1).applyMatrix4(moved);
  expect(ahead.x).toBeCloseTo(-2);
  expect(ahead.z).toBeCloseTo(5);
});

function poseFrom(m: T.Matrix4) {
  const p = new T.Vector3();
  const q = new T.Quaternion();
  m.decompose(p, q, new T.Vector3());
  return [...p.toArray(), ...q.toArray()];
}

test("a drag follows the pointer on the ground and keeps the scene's height", () => {
  const start = { x: 1, y: 0.7, z: 1, yaw: 0.3 };
  expect(dragged(start, { x: 2, z: 2 }, { x: 2.5, z: 1 })).toEqual({
    x: 1.5,
    y: 0.7,
    z: 0,
    yaw: 0.3,
  });
});

test("the yaw handle turns by the angle swept about the origin", () => {
  const start = { x: 1, y: 0, z: 1, yaw: 0 };
  // From straight ahead (+Z) to the right (+X): a quarter turn.
  const next = turned(start, { x: 1, z: 2 }, { x: 2, z: 1 });
  expect(next.yaw).toBeCloseTo(Math.PI / 2);
  expect(next.x).toBe(1);
  expect(wrap(3 * Math.PI)).toBeCloseTo(Math.PI);
  expect(wrap(-Math.PI)).toBeCloseTo(Math.PI);
  expect(turned({ ...start, yaw: 3 }, { x: 1, z: 2 }, { x: 2, z: 1 }).yaw).toBeCloseTo(
    3 + Math.PI / 2 - 2 * Math.PI,
  );
});

test("the pose body is the anchor origin in the place frame, with a hand's uncertainty", () => {
  expect(poseBody({ x: 1.234567, y: -0, z: -2, yaw: -Math.PI / 4 })).toEqual({
    mode: "set",
    x: 1.2346,
    y: 0,
    z: -2,
    yawDeg: -45,
    uncertaintyM: 0.25,
    uncertaintyDeg: 5,
  });
  expect(poseBody({ x: 0, y: 0, z: 0, yaw: 4 * Math.PI }).yawDeg).toBe(0);
});

test("a slide eases in and out between rigid poses", () => {
  expect(ease(0)).toBe(0);
  expect(ease(0.5)).toBeCloseTo(0.5);
  expect(ease(1)).toBe(1);
  expect(ease(2)).toBe(1);
  expect(ease(0.1)).toBeLessThan(0.1);
  const a = matrixOf([0, 0, 0, 0, 0, 0, 1]);
  const b = matrixOf([2, 0, 0, ...turn(90)]);
  const mid = poseFrom(between(a, b, 0.5));
  expect(mid[0]).toBeCloseTo(1);
  expect(yawOf(mid)).toBeCloseTo(Math.PI / 4);
});

test("a node's pose key matches its element row, whatever the quaternion's sign", () => {
  const pose = [1, 2, 3, ...turn(40)];
  const q = new T.Quaternion().fromArray(pose, 3).normalize();
  const node = new T.Mesh();
  node.position.fromArray(pose);
  node.quaternion.copy(q);
  expect(poseKey(node.position.toArray(), node.quaternion.toArray())).toBe(
    poseKey(pose, pose.slice(3)),
  );
  expect(poseKey(pose, [-q.x, -q.y, -q.z, -q.w])).toBe(poseKey(pose, pose.slice(3)));
  expect(poseKey([1, 2, 3.01], pose.slice(3))).not.toBe(poseKey(pose, pose.slice(3)));
});

test("element ids name their sensor; batch moves are checked", () => {
  expect(sensorOf("mesh:s1:4")).toBe("s1");
  expect(sensorOf("kf:s1:120")).toBe("s1");
  expect(sensorOf("agent:model:x")).toBeUndefined();
  const pose = [0, 0, 0, 0, 0, 0, 1];
  const good = { scanId: "a", from: { pose }, to: { pose } };
  expect(
    movesOf({ moves: [good, { scanId: "b", from: { pose: [0] }, to: { pose } }, null] }),
  ).toEqual([good]);
  expect(movesOf(null)).toEqual([]);
});
