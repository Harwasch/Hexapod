/**
 * Writes the film's world.json and timeline.json from the engine's own plan, terrain, oaks and
 * camera rig. Deterministic: the same bytes on every run.
 *
 *   pnpm exec tsx tools/film/timeline/export.ts
 */
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { makePlan } from "../../../apps/web/src/lab/world/plan";
import { buildTimeline } from "./src/timeline";
import { buildWorld } from "./src/world";

const out = join(dirname(fileURLToPath(import.meta.url)), "out");
mkdirSync(out, { recursive: true });
const write = (name: string, data: unknown) => {
  const text = `${JSON.stringify(data)}\n`;
  writeFileSync(join(out, name), text);
  console.info(`${name}: ${(text.length / 1e6).toFixed(2)} MB`);
};
write("world.json", buildWorld(makePlan()));
write("timeline.json", buildTimeline(makePlan()));
