import { expect, it } from "vitest";
import type { SimObject } from "../objects";
import { withSandbox, type Manifest, type BoxGeom } from "./manifest";
import { Engine } from "./engine";
import { loadMujoco } from "./mujoco";

const chair = "agent:model:chair";
const desk = "agent:model:desk";
const cube = [-0.25, 0.25].flatMap((x) =>
  [-0.25, 0.25].flatMap((y) => [0, 0.5].flatMap((z) => [x, y, z])),
);
function solid(id: string, version = 2) {
  return { id, version, movable: true, mass: 1, friction: 0.5, parts: [cube] };
}
const floor: BoxGeom = { type: "box", pos: [0, 0, -0.5], size: [6, 6, 0.5], quat: [1, 0, 0, 0] };
const wall: BoxGeom = { ...floor, pos: [2.25, 0, 1], size: [0.1, 2, 1] };
const room: Manifest = {
  version: 1,
  up: "z",
  units: "m",
  shell: [floor, wall],
  objects: [solid(chair)],
};
function move(id: string, model: number, live: number): SimObject {
  return {
    id,
    hidden: false,
    version: 2,
    offset: [model, 0, 0, 0, 0, 0, 1],
    liveOffset: [live, 0, 0, 0, Math.SQRT1_2, 0, Math.SQRT1_2],
    positions: new Float32Array(
      cube.flatMap((x, i) => (i % 3 === 0 ? [x, cube[i + 2]!, -cube[i + 1]!] : [])),
    ),
    indices: new Uint32Array([0, 1, 2, 1, 3, 2, 4, 5, 6, 5, 7, 6, 0, 4, 1, 2, 6, 3]),
  };
}

it.each([2, 0])(
  "seeds version %i with a positive quarter turn in MuJoCo order on a touching floor",
  (version) => {
    const scene = {
      ...room,
      objects: [{ ...solid(chair, version), parts: version ? [cube] : [] }],
    };
    const start = withSandbox(scene, [move(chair, -1, 1)]);
    const pose = start.poses.get(chair)!;
    expect(pose.pos[0]).toBe(1);
    [Math.SQRT1_2, 0, 0, Math.SQRT1_2].forEach((x, i) => expect(pose.quat[i]).toBeCloseTo(x));
    expect(start.live.has(chair)).toBe(true);
    expect(start.manifest.objects[0]?.parts).toHaveLength(1);
    expect(Boolean(start.manifest.objects[0]?.approximate)).toBe(!version);
  },
);

it("requires the agent id, current revision or usable current stand-in and visibility", () => {
  for (const [obj, s] of [
    [solid("chair"), move("chair", 0, 1)],
    [solid(desk), move(chair, 0, 1)],
    [solid(chair, 1), move(chair, 0, 1)],
    [solid(chair, 0), { ...move(chair, 0, 1), indices: new Uint32Array() }],
    [solid(chair), { ...move(chair, 0, 1), hidden: true }],
  ] as const) {
    const start = withSandbox({ ...room, objects: [obj] }, [s]);
    expect(start.poses.get(s.id)?.pos[0]).toBe(0);
    expect(start.live.size).toBe(0);
  }
});

it("falls back to owner offsets on wall overlap and rechecks other live poses", () => {
  const start = withSandbox({ ...room, objects: [solid(desk), solid(chair, 0)] }, [
    move(desk, -2, -1),
    move(chair, -1, 2),
  ]);
  expect(start.poses.get(chair)?.pos[0]).toBe(-1);
  expect(start.poses.get(desk)?.pos[0]).toBe(-2);
  expect(start.live.size).toBe(0);
});

it("rejects both sides of a conflict and respects the visibility and offset of fixed objects", () => {
  const scene = { ...room, objects: [solid(chair), { ...solid(desk), movable: false }] };
  const a = move(chair, -1, 1);
  expect(withSandbox(scene, [a, move(desk, -2, 1.25)]).live.size).toBe(0);
  const fixed = { ...move(desk, 1.25, 0), liveOffset: undefined };
  expect(withSandbox(scene, [a, fixed]).live.size).toBe(0);
  expect(withSandbox(scene, [a, { ...fixed, hidden: true }]).live.has(chair)).toBe(true);
  // A rotated corner clears the desk even though the axis-aligned bounds intersect.
  const diagonal: SimObject = {
    ...a,
    liveOffset: [0, 0, 0, 0, Math.sin(Math.PI / 8), 0, Math.cos(Math.PI / 8)],
  };
  const far: SimObject = { ...fixed, offset: [0.56, 0, 0.56, 0, 0, 0, 1] };
  expect(withSandbox(scene, [diagonal, far]).live.has(chair)).toBe(true);
});

it("plans around the resolved chair and resets it to the same position on all three tries", async () => {
  const s = move(chair, -3, 0);
  const engine = new Engine(await loadMujoco(), {
    scene: room,
    objects: [s],
    robot: "floor-cleaner",
    job: { kind: "goto", from: { at: [-1.5, 0, 0] }, to: [1.5, 0, 0], tries: 3 },
  });
  try {
    expect(engine.live).toEqual(new Set([chair]));
    expect(engine.result.path.some((p) => Math.abs(p[2]) > 0.25)).toBe(true);
    s.liveOffset = undefined;
    for (let n = 0; n < 3; n++) {
      expect(engine.attempt).toBe(n);
      const body = engine.frame().bodies.find((b) => b.id === chair)!;
      expect(body.pos[0]).toBeCloseTo(0);
      expect(body.quat[1]).toBeCloseTo(Math.SQRT1_2);
      while (engine.attempt === n && engine.step()) {
        /* advance to the next reset */
      }
    }
  } finally {
    engine.dispose();
  }
}, 60000);

it("allows face contact with a fixed object after a quarter turn", () => {
  const scene = { ...room, objects: [solid(chair), { ...solid(desk), movable: false }] };
  const fixed = { ...move(desk, 0.5, 0), liveOffset: undefined };
  expect(withSandbox(scene, [move(chair, -2, 0), fixed]).live.has(chair)).toBe(true);
});
