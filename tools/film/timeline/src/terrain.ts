/**
 * The film's ground: the real place's lidar terrain on nested grids (tools/film/site), installed
 * as the engine's height source so the plan, the gait and the camera rig all stand on it.
 *
 * Heights are read exactly as Blender reads world.json (blender/world/data.py Terrain.sample):
 * the finest grid that covers a point, bilinear, the edge value outside. So the robot's feet and
 * the cameras sit on the very surface Blender meshes.
 */
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import {
  type HeightSource,
  proceduralHeight,
  setHeightSource,
} from "../../../../apps/web/src/lab/world/terrain";

/** Blender-frame grid: x = x0 + i * spacing, y = y0 + j * spacing, heights[j * nx + i]. */
export interface Grid {
  name: string;
  x0: number;
  y0: number;
  spacing: number;
  nx: number;
  ny: number;
  heights: number[];
}

const bySpacing = (grids: readonly Grid[]) => [...grids].sort((a, b) => a.spacing - b.spacing);

/** Height at Blender (x, y) on the finest covering grid of `sorted` (finest first), bilinear. */
function sample(sorted: readonly Grid[], x: number, y: number): number {
  let g = sorted[sorted.length - 1];
  for (const c of sorted) {
    if (
      x >= c.x0 &&
      x <= c.x0 + (c.nx - 1) * c.spacing &&
      y >= c.y0 &&
      y <= c.y0 + (c.ny - 1) * c.spacing
    ) {
      g = c;
      break;
    }
  }
  if (!g) throw new Error("no terrain grids");
  const fx = Math.min(Math.max((x - g.x0) / g.spacing, 0), g.nx - 1.000001);
  const fy = Math.min(Math.max((y - g.y0) / g.spacing, 0), g.ny - 1.000001);
  const i = Math.floor(fx);
  const j = Math.floor(fy);
  const u = fx - i;
  const v = fy - j;
  const k = j * g.nx + i;
  const hs = g.heights;
  return (
    (hs[k] ?? 0) * (1 - u) * (1 - v) +
    (hs[k + 1] ?? 0) * u * (1 - v) +
    (hs[k + g.nx] ?? 0) * (1 - u) * v +
    (hs[k + g.nx + 1] ?? 0) * u * v
  );
}

/** Height at Blender (x, y): the finest grid that covers it, bilinear (data.py Grid.sample). */
export function gridHeight(grids: readonly Grid[], x: number, y: number): number {
  return sample(bySpacing(grids), x, y);
}

/** The grids as an engine height source (engine x, z; Blender y = -z). */
export function gridSource(grids: readonly Grid[]): HeightSource {
  const sorted = bySpacing(grids);
  return (x, z) => sample(sorted, x, -z);
}

/** Stand the engine on these grids (null: back to its procedural hill). */
export function useGrids(grids: readonly Grid[] | null): void {
  setHeightSource(grids ? gridSource(grids) : null);
}

/** The procedural hill's height at the swath centre: the real terrain is lifted to meet it. */
export const DATUM = Math.round(proceduralHeight(0, 0) * 1000) / 1000;

export interface Oak {
  x: number;
  y: number;
  crown: number;
  species: "valley" | "blue" | "valley-wide";
  scale: number;
  yaw: number;
  tall: number;
  lean: number;
  leanTo: number;
  tone: number;
  warm: number;
}

export interface Site {
  version: number;
  name: string;
  centre: { utm: number[]; epsg: number; lonlat: number[] };
  rotationDeg: number;
  datumNavd88: number;
  grids: Grid[];
  oaks: Oak[];
  shrubs: { x: number; y: number; scale: number; yaw: number }[];
  albedo: Record<string, unknown>;
  sources: unknown[];
}

export const SITE_PATH =
  process.env.HEX_FILM_SITE ??
  join(
    process.env.HEX_FILM_ASSETS ?? join(homedir(), ".cache/hex-film/assets"),
    "site/oak-bench/derived/site.json",
  );

/** site.json (tools/film/site/prepare.py), with its heights lifted onto the film's datum. */
export function loadSite(path = SITE_PATH): Site {
  if (!existsSync(path))
    throw new Error(
      `${path} is missing: run tools/film/site/sources.py, then prepare.py (see tools/film/site/README.md)`,
    );
  const site = JSON.parse(readFileSync(path, "utf8")) as Site;
  for (const g of site.grids)
    g.heights = g.heights.map((h) => Math.round((h + DATUM) * 1000) / 1000);
  return site;
}
