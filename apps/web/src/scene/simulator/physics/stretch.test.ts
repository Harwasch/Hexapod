import { describe, expect, it } from "vitest";
import { Engine, type Job, type SimEvent } from "./engine";
import type { Manifest, ManifestObject } from "./manifest";
import { loadMujoco as load } from "./mujoco";

import fixture from "./fixtures/room.json";

const room = fixture as Manifest;
// Physics (x, y, z) as a scene point. The room: doorway at x 0.6..1.4 in the wall along y = 0;
// a table 1.4 x 0.9 m, 75 cm high, centred on (0.8, -1.4).
const scene = (x: number, y: number, z = 0) => [x, z, -y] as [number, number, number];

/** A box standing on a surface, loose unless said otherwise. */
function box(
  size: [number, number, number],
  on: [number, number, number],
  change: Partial<ManifestObject> = {},
): ManifestObject {
  const part: number[] = [];
  for (const x of [-0.5, 0.5])
    for (const y of [-0.5, 0.5])
      for (const z of [0, 1])
        part.push(on[0] + x * size[0], on[1] + y * size[1], on[2] + z * size[2]);
  return { id: "thing", movable: true, mass: 0.4, friction: 0.6, parts: [part], ...change };
}

async function run(thing: ManifestObject | undefined, job: Partial<Job> & { to: Job["to"] }) {
  const fixed = room.objects.map((o) => ({ ...o, movable: false }));
  const events: SimEvent[] = [];
  const engine = new Engine(
    await load(),
    {
      scene: { ...room, objects: thing ? [...fixed, thing] : fixed },
      robot: "stretch-3",
      job: { kind: "pick", object: "thing", from: { at: scene(-1.5, -1.6) }, ...job },
    },
    (m) => m.event && events.push(m.event),
  );
  const result = engine.runAll();
  const last = engine.frame().bodies;
  if (process.env.SHOW) console.info(JSON.stringify(events), engine.time);
  engine.dispose();
  return { result, events, last };
}

const FLOOR = 0;
const TABLE = 0.755;

describe("Stretch 3", () => {
  it("drives through the doorway", async () => {
    const { result } = await run(undefined, {
      kind: "goto",
      to: scene(1.8, 1.6),
      object: undefined,
    });
    expect(result.failures).toEqual([]);
  }, 60_000);

  it("takes a box off the floor and puts it on the table", async () => {
    const { result } = await run(box([0.06, 0.08, 0.12], [-0.6, -0.9, FLOOR]), {
      to: scene(0.45, -1.2, TABLE),
    });
    expect(result.failures).toEqual([]);
    expect(result.passed).toBe(1);
  }, 60_000);

  it("takes a bottle off the table to the floor of the next room", async () => {
    const { result } = await run(box([0.07, 0.07, 0.24], [0.5, -1.15, TABLE]), {
      to: scene(1.6, 1.4),
    });
    expect(result.failures).toEqual([]);
    expect(result.passed).toBe(1);
  }, 60_000);

  it("takes a small block off a crate, and keeps hold of it through every turn", async () => {
    const { result } = await run(box([0.04, 0.04, 0.04], [-1.5, 1.2, 0.405], { mass: 1 }), {
      to: scene(1.8, 1.5),
    });
    expect(result.failures).toEqual([]);
  }, 60_000);

  it("does it three times over, from a slightly different start each time", async () => {
    const { result } = await run(box([0.06, 0.08, 0.12], [-0.6, -0.9, FLOOR]), {
      to: scene(-2.2, -0.8),
      tries: 3,
    });
    expect(result.failures).toEqual([]);
    expect(result.passed).toBe(3);
  }, 60_000);

  it("says a spot up on the table is no place to drive to", async () => {
    const { result } = await run(undefined, {
      kind: "goto",
      object: undefined,
      to: scene(0.8, -1.4),
    });
    expect(result.failures[0]?.why).toMatch(/75 cm up/);
  }, 60_000);

  it.each([
    ["fixed", box([0.06, 0.06, 0.1], [-0.6, -0.9, 0], { movable: false }), /fixed/],
    ["too-heavy", box([0.06, 0.06, 0.1], [-0.6, -0.9, 0], { mass: 4.2 }), /4\.2 kg: it lifts 2 kg/],
    ["too-wide", box([0.3, 0.25, 0.2], [-0.6, -0.9, 0]), /25 cm across/],
    ["too-flat", box([0.03, 0.15, 0.02], [-0.6, -0.9, 0]), /2 cm tall/],
    ["out-of-reach", box([0.06, 0.06, 0.1], [-0.6, -0.9, 1.9]), /reach/],
  ])(
    "says why not: %s",
    async (code, thing, why) => {
      const { result } = await run(thing, { to: scene(-0.6, 1) });
      expect(result.failures.map((f) => f.code)).toEqual([code]);
      expect(result.failures[0]?.why).toMatch(why);
    },
    60_000,
  );
});
