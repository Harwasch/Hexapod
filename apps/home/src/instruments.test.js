import { readdirSync, readFileSync } from "node:fs";
import { gunzipSync, gzipSync } from "node:zlib";
import { it, expect } from "vitest";
import { decode } from "./mesh.js";

const read = (name) => readFileSync("models/studio/" + name);
const instruments = {
  phone: ["phone", "glass"],
  thermal: ["thermal"],
  air: ["air"],
  motion: ["motion"],
  puck: ["puck", "glass"],
  tag: ["tagcard", "tagdisc"],
  plc: ["plc"],
  power: ["clamp"],
  vib: ["vib"],
  any: ["tricam"],
  robot: ["qbody", "qhip", "qthigh", "qshin"],
  state: ["ubody", "uhead", "uarm", "ufore", "uthigh", "ushin", "ufoot"],
  leak: ["leak", "drop"],
  weather: ["weather", "cups"],
  scale: ["scale", "glass"],
};
it.each(Object.entries(instruments))(
  "packs a complete %s kit using the common instrument finishes",
  (name, parts) => {
    const packed = read(name + ".mesh");
    const { meta, geometry } = decode(Uint8Array.from(gunzipSync(packed)).buffer);
    expect(meta.finishMaps).toBe("instruments");
    for (const key of parts) expect(meta.parts[key][1]).toBeGreaterThan(0);
    expect(meta.parts.shadow[1]).toBeGreaterThan(0);
    // Count every submitted instance, including one shadow per foot.
    const copies = name === "robot" ? 4 : name === "state" ? 2 : 1;
    let drawn = meta.idx;
    if (copies > 1) {
      for (const [key, [, count]] of Object.entries(meta.parts))
        if (!["qbody", "ubody", "uhead"].includes(key)) drawn += (copies - 1) * count;
    }
    expect(drawn / 3).toBeLessThanOrEqual(copies > 1 ? 25000 : 15000);
    const indices = new Uint16Array(geometry, meta.verts * 16);
    expect(indices.every((i) => i < meta.verts)).toBe(true);
    const maps = [name + "-base", meta.finishMaps + "-normal", meta.finishMaps + "-orm"];
    const bytes = maps.reduce((n, map) => n + gzipSync(read(map + ".webp")).length, packed.length);
    expect(bytes).toBeLessThanOrEqual(350000);
  },
);

it("keeps the complete sensor download including the studio environment under 3 MB", () => {
  // Vite emits identical maps once. Count the original kit files as well,
  // even on a cold load that hasn't visited the other sections yet.
  const files = readdirSync("models/studio")
    .filter((name) => !name.startsWith("drone"))
    .map((name) => "studio/" + name);
  files.push("bots.mesh", "drone/gear.mesh", "sensors/gear.mesh");
  const seen = new Set();
  let total = 0;
  for (const name of files) {
    const data = readFileSync("models/" + name);
    const key = data.toString("base64");
    if (!seen.has(key)) total += name.endsWith(".mesh") ? data.length : gzipSync(data).length;
    seen.add(key);
  }
  expect(total).toBeLessThan(3000000);
});
