import { describe, expect, it } from "vitest";
import { Engine, type SimEvent } from "./engine";
import type { SimObject } from "../objects";
import type { Manifest } from "./manifest";
import { loadMujoco as load } from "./mujoco";

import fixture from "./fixtures/room.json";

const room = fixture as Manifest;

// Scene frame (Y up): physics (x, y, z) is scene (x, z, -y). The synthetic room is 6 x 5 m,
// with a wall across it at physics y = 0 and an 80 cm doorway at x 0.6..1.4.
const scene = (x: number, y: number) => [x, 0, -y] as [number, number, number];

describe("floor cleaner in the scanned room", () => {
  it("drives through the doorway to the far room", async () => {
    const mj = await load();
    const events: SimEvent[] = [];
    let frames = 0;
    const e = new Engine(
      mj,
      {
        scene: room,
        robot: "floor-cleaner",
        job: { kind: "goto", from: { at: scene(-1.5, -1.6) }, to: scene(1.8, 1.6), tries: 3 },
      },
      (m) => {
        if (m.event) events.push(m.event);
        if (m.frame) frames++;
      },
    );
    const r = e.runAll();
    e.dispose();
    expect(r.failures).toEqual([]);
    expect(r.ok).toBe(true);
    expect(r.passed).toBe(3);
    // The route crosses the wall line (z = 0) inside the doorway, clear of both jambs.
    const crossings = r.path.slice(1).flatMap((b, i) => {
      const a = r.path[i];
      if (!a) return [];
      if (Math.sign(a[2]) === Math.sign(b[2])) return [];
      return [a[0] + ((b[0] - a[0]) * a[2]) / (a[2] - b[2])];
    });
    expect(crossings).toHaveLength(1);
    expect(crossings[0]).toBeGreaterThan(0.6 + 0.17);
    expect(crossings[0]).toBeLessThan(1.4 - 0.17);
    // Every move is recorded at the frame rate, about 25 a second.
    expect(frames).toBeGreaterThan(25 * 10);
    expect(events.filter((x) => x.kind === "done")).toHaveLength(3);
  }, 60_000);

  it("parks under the table: things above its top don't block it", async () => {
    const mj = await load();
    const e = new Engine(mj, {
      scene: room,
      robot: "floor-cleaner",
      job: { kind: "goto", from: { at: scene(-1.5, -1.6) }, to: scene(0.8, -1.4) },
    });
    const r = e.runAll();
    e.dispose();
    expect(r.ok).toBe(true);
  }, 60_000);

  it("finds no way when a sandbox edit puts the crate in the doorway", async () => {
    const mj = await load();
    const crate = room.objects.find((o) => o.id === "crate-1")!;
    // As built at physics (-1.5, 1.2); moved by (2.5, -1.2) physics = (2.5, 0, 1.2) scene.
    const edited: SimObject = {
      id: "crate-1",
      offset: [2.5, 0, 1.2, 0, 0, 0, 1],
      hidden: false,
      version: crate.version ?? 1,
      positions: new Float32Array(),
      indices: new Uint32Array(),
    };
    const e = new Engine(mj, {
      scene: room,
      objects: [edited],
      robot: "floor-cleaner",
      job: { kind: "goto", from: { at: scene(-1.5, -1.6) }, to: scene(1.8, 1.6) },
    });
    const r = e.runAll();
    e.dispose();
    expect(r.ok).toBe(false);
    expect(r.failures.map((f) => f.code)).toEqual(["no-route"]);
    expect(r.failures[0]?.why).toMatch(/narrower than the 34 cm robot/);
  }, 60_000);

  it("says when the spot itself is too tight", async () => {
    const mj = await load();
    const e = new Engine(mj, {
      scene: room,
      robot: "floor-cleaner",
      // 5 cm from the corner of two walls.
      job: { kind: "goto", from: { at: scene(-1.5, -1.6) }, to: scene(2.88, 2.38) },
    });
    const r = e.runAll();
    e.dispose();
    expect(r.failures.map((f) => f.code)).toEqual(["goal-blocked"]);
  }, 60_000);
});
