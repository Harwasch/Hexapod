/**
 * Writes the film's world.json and timeline.json from the engine's own plan and camera rig,
 * standing on the real place (tools/film/site: USGS lidar and NAIP imagery, cached in
 * ~/.cache/hex-film/assets/site). Deterministic: the same bytes on every run from the same cache.
 *
 *   pnpm exec tsx tools/film/timeline/export.ts
 *   HEX_FILM_SITE=procedural pnpm exec tsx tools/film/timeline/export.ts   # the engine's own hill
 */
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { makePlan } from "../../../apps/web/src/lab/world/plan";
import { loadSite, useGrids } from "./src/terrain";
import { buildTimeline } from "./src/timeline";
import { buildWorld } from "./src/world";

const out = join(dirname(fileURLToPath(import.meta.url)), "out");
mkdirSync(out, { recursive: true });
const write = (name: string, data: unknown) => {
  const text = `${JSON.stringify(data)}\n`;
  writeFileSync(join(out, name), text);
  console.info(`${name}: ${(text.length / 1e6).toFixed(2)} MB`);
};
const site = process.env.HEX_FILM_SITE === "procedural" ? null : loadSite();
// Everything after this stands on the site's grids: the broom targets, the gait, the cameras.
useGrids(site ? site.grids : null);
write("world.json", buildWorld(makePlan(), site));
write("timeline.json", buildTimeline(makePlan()));
