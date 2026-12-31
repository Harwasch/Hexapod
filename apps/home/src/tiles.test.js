import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { decode } from "./mesh.js";
import { tileFraming } from "./studio.js";
import { afterAll, beforeAll, expect, it, vi } from "vitest";

const tiles = {};
const kit = {
  draw: vi.fn(),
  ring: vi.fn(),
  E: { gl: { POINTS: 0 }, lines: vi.fn(), dpr: 1 },
};

beforeAll(async () => {
  vi.stubGlobal("window", {});
  await import("./place.js");
  await import("./twin.js");
  const { registerTiles } = await import("./tiles.js");
  registerTiles(
    (id, _, draw) => (tiles[id] = { draw, el: { removeAttribute: vi.fn() } }),
    (tile, orbit) => (tile.orbit = orbit),
    () => kit,
    false,
  );
});
afterAll(() => vi.unstubAllGlobals());

function pose(id, t) {
  const tile = tiles["s-" + id];
  tile.draw(tile, 162, 162, 0, t);
  expect(kit.draw.mock.lastCall[2].studio).toBe(id);
  return kit.draw.mock.lastCall[1];
}

it.each([0, 0.18, 0.58, 2])("matches the shared robot rigs and all ten markers at %s s", (t) => {
  const { four, human, T, chain } = window.Place;
  const actor = { p: [0, 0, 0], h: 0, s: t * 0.5, v: 1 };
  const offset = (rig, z) => rig.L.map(([key, m, red]) => [key, chain(T(0, 0, z), m), red]);
  const dog = offset(four({ ...actor, sp: 0.8 }, t, 0), -0.33);
  const walker = offset(human({ ...actor, sp: 0.85 }, t, 0, 0, 0), -0.68);
  expect(pose("robot", t)).toEqual(dog);
  expect(pose("state", t)).toEqual(walker);
  const points = kit.E.lines.mock.lastCall[1];
  expect(points).toHaveLength(40);
  expect(points).toEqual(
    walker
      .slice(2)
      .flatMap(([, m], i) => [m[12], m[13], m[14], 0.55 + 0.45 * Math.sin(t * 4 - (i + 2))]),
  );
});

it("switches the falling drop to a ripple at the impact point", () => {
  const { T } = window.Place;
  const sensor = ["leak", T(0, 0, 0.02)];
  const phase = (2 * 0.7) % 1;
  expect(pose("leak", 2)).toEqual([
    sensor,
    ["drop", T(0.13, -0.1, 0.19 - 0.24 * (phase / 0.62) ** 2)],
  ]);
  expect(kit.ring).not.toHaveBeenCalled();
  expect(pose("leak", 1)).toEqual([sensor]);
  const ripple = (0.7 - 0.62) / 0.38;
  expect(kit.ring.mock.lastCall.slice(1, 3)).toEqual([[0.13, -0.1, -0.038], 0.02 + 0.05 * ripple]);
});

it("rotates the cups on the original spindle while the probe stays fixed", () => {
  const { T, chain, RZ } = window.Place;
  for (const t of [0, 1, 2]) {
    expect(pose("weather", t)).toEqual([
      ["weather", T(0, 0, 0.04)],
      ["cups", chain(T(0, 0.08, 0.2), RZ(t * 3.4))],
    ]);
  }
});

// Check the camera against the actual packed vertices, independent of
// the swept bounds used for framing the moving parts.
function inside(vp, parts, meta, geometry) {
  const xyz = new Uint16Array(geometry, 0, meta.verts * 4);
  const indices = new Uint16Array(geometry, meta.verts * 16);
  const step = (meta.hi - meta.lo) / 65535;
  for (const [key, transform] of parts) {
    const m = window.Place.chain(vp, transform);
    const [start, n] = meta.parts[key];
    for (let j = start; j < start + n; j++) {
      const i = indices[j] * 4;
      const x = meta.lo + xyz[i] * step,
        y = meta.lo + xyz[i + 1] * step,
        z = meta.lo + xyz[i + 2] * step;
      const w = m[3] * x + m[7] * y + m[11] * z + m[15];
      for (const k of [0, 1])
        if (Math.abs(m[k] * x + m[k + 4] * y + m[k + 8] * z + m[k + 12]) >= w) return false;
    }
  }
  return true;
}

it.each(["robot", "state", "leak", "weather"])(
  "holds %s framing steady across the full motion",
  (id) => {
    const mesh = gunzipSync(readFileSync("models/studio/" + id + ".mesh"));
    const { meta, geometry } = decode(Uint8Array.from(mesh).buffer);
    const frame = tileFraming(meta, geometry);
    const { orbit, sensor } = tiles["s-" + id];
    const { az, el, d } = orbit;
    for (const angle of [az, 0, Math.PI / 2, Math.PI]) {
      Object.assign(orbit, {
        az: angle,
        el: angle === az ? el : 0.45,
        d: angle === az ? d : d * 0.8,
      });
      let first;
      for (let i = 0; i < 32; i++) {
        const parts = pose(id, i * 0.05);
        const { m } = kit.draw.mock.lastCall[0];
        frame(m, parts, sensor.scale);
        first ??= m;
        expect(m).toEqual(first);
        expect(inside(m, parts, meta, geometry)).toBe(true);
      }
    }
    Object.assign(orbit, { az, el, d });
  },
);
