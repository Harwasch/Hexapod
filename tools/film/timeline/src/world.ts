/**
 * world.json: the hillside, in Blender coordinates. With a site (the real place, terrain.ts
 * loadSite) the terrain is its lidar heights on four nested grids, the oaks are the crowns its
 * imagery shows and the shrubs its brush; without one, the engine's procedural hill (heightAt
 * sampled on the grids, placeOaks at the "high" tier). Broom is the plan's 412 targets.
 */
import { Ground } from "../../../../apps/web/src/lab/world/ground";
import { placeOaks, SHAPES } from "../../../../apps/web/src/lab/world/oaks";
import {
  type Plan,
  ROW_SPACING,
  ROWS,
  rowDir,
  rowZ,
} from "../../../../apps/web/src/lab/world/plan";
import { heightAt, SWATH, SWATH_ACRES } from "../../../../apps/web/src/lab/world/terrain";
import { round, roundVec, toBlender } from "./coords";
import { type Grid, gridHeight, type Site } from "./terrain";

/**
 * near: the swath, the chase along row 0 and the oaks on its lower edge, at 0.5 m.
 * mid: what the descent flies over and the overview looks down on, at 2 m.
 * far: to the ridges and the horizon, 2.6 km across like the engine's terrain mesh, at 10 m.
 */
export const GRIDS = [
  { name: "near", x0: -90, x1: 90, y0: -100, y1: 80, spacing: 0.5 },
  { name: "mid", x0: -400, x1: 400, y0: -440, y1: 400, spacing: 2 },
  { name: "far", x0: -1300, x1: 1300, y0: -1300, y1: 1300, spacing: 10 },
] as const;

export function sampleGrid(g: (typeof GRIDS)[number]): Grid {
  const nx = Math.round((g.x1 - g.x0) / g.spacing) + 1;
  const ny = Math.round((g.y1 - g.y0) / g.spacing) + 1;
  const heights: number[] = [];
  for (let j = 0; j < ny; j++) {
    const y = g.y0 + j * g.spacing;
    for (let i = 0; i < nx; i++) heights.push(round(heightAt(g.x0 + i * g.spacing, -y), 3));
  }
  return { name: g.name, x0: g.x0, y0: g.y0, spacing: g.spacing, nx, ny, heights };
}

const SPECIES = ["valley", "blue", "valley-wide"] as const;

/** The site's crowns as world.json oaks, trunk base sunk 0.35 m as the engine sinks it. */
export function siteOaks(site: Site) {
  return site.oaks.map((o, i) => {
    const variant = SPECIES.indexOf(o.species);
    return {
      id: i,
      pos: roundVec([o.x, o.y, gridHeight(site.grids, o.x, o.y) - 0.35], 3),
      scale: round(o.scale),
      yaw: round(o.yaw),
      species: o.species,
      variant: variant < 0 ? 0 : variant,
      form: 0,
      radius: round(o.crown / 2, 3),
      crown: round(o.crown, 2),
      wide: 1,
      tall: round(o.tall),
      lean: round(o.lean),
      leanAxis: roundVec([Math.cos(o.leanTo), Math.sin(o.leanTo), 0]),
      tone: round(o.tone),
      warm: round(o.warm),
    };
  });
}

/** The site's shrubs (coyote brush, poison oak in the draws), standing on the terrain. */
export function siteShrubs(site: Site) {
  return site.shrubs.map((s) => ({
    pos: roundVec([s.x, s.y, gridHeight(site.grids, s.x, s.y) - 0.05], 3),
    scale: round(s.scale, 3),
    yaw: round(s.yaw, 3),
  }));
}

function proceduralOaks() {
  // placeOaks reads lean from the engine's rendered ground (the "high" tier's 512-segment
  // mesh), so build that ground the way world.ts does.
  const ground = new Ground(512);
  const { n, coords, heights } = ground;
  for (let j = 0; j < n; j++)
    for (let i = 0; i < n; i++) heights[j * n + i] = heightAt(coords[i] ?? 0, coords[j] ?? 0);
  return placeOaks("high", ground).map((o, i) => ({
    id: i,
    // On heightAt (the film's terrain), sunk 0.35 m as the engine sinks it.
    pos: roundVec(toBlender(o.x, heightAt(o.x, o.z) - 0.35, o.z), 3),
    scale: round(o.scale),
    yaw: round(o.yaw),
    species: SPECIES[o.variant] ?? "valley",
    variant: o.variant,
    form: o.form,
    radius: round(o.radius, 3),
    wide: round(o.wide),
    tall: round(o.tall),
    lean: round(o.lean),
    // The engine tilts the tree by `lean` about this axis (oaks.ts buildOaks), here in Blender.
    leanAxis: roundVec(toBlender(Math.sin(o.leanTo), 0, -Math.cos(o.leanTo))),
    tone: round(o.tone),
    warm: round(o.warm),
  }));
}

/** The world; call with the engine already standing on the site's grids (terrain.ts useGrids). */
export function buildWorld(plan: Plan, site: Site | null = null) {
  const oaks = site ? siteOaks(site) : proceduralOaks();
  const broom = plan.targets.map((t, id) => ({
    id,
    pos: roundVec(toBlender(t.x, t.y, t.z), 4),
    scale: round(t.scale),
    yaw: round(t.turn),
    row: t.row,
    confidence: round(t.confidence, 3),
    pulledAtSim: round(t.pulledAt, 3),
  }));
  const rows = Array.from({ length: ROWS }, (_, k) => {
    const dir = rowDir(k);
    const xs = [SWATH.x0 + 1.5, SWATH.x1 - 1.5];
    const [from, to] = dir > 0 ? xs : [...xs].reverse();
    return {
      row: k,
      y: round(-rowZ(k)),
      from: roundVec(toBlender(from ?? 0, heightAt(from ?? 0, rowZ(k)), rowZ(k)), 3),
      to: roundVec(toBlender(to ?? 0, heightAt(to ?? 0, rowZ(k)), rowZ(k)), 3),
      dir,
    };
  });
  return {
    version: 1,
    units: "m",
    frame: "blender (x, -z, y) of the engine's (x, y, z); +x east, +y north, +z up",
    source: site
      ? `${site.name}: USGS 3DEP lidar and USDA NAIP 2018 (tools/film/site); plan.ts makePlan`
      : "apps/web/src/lab (terrain.ts heightAt, oaks.ts placeOaks high tier, plan.ts makePlan)",
    site: site
      ? {
          name: site.name,
          centre: site.centre,
          rotationDeg: site.rotationDeg,
          datumNavd88: site.datumNavd88,
          frame:
            "film +y is true bearing 360 - rotationDeg; z is NAVD88 - datumNavd88 + the procedural hill's height at the centre",
          sources: site.sources,
        }
      : null,
    terrain: {
      note: "nested grids; use the finest grid that covers a point",
      grids: site ? site.grids : GRIDS.map(sampleGrid),
    },
    albedo: site ? site.albedo : null,
    oakShapes: SHAPES.map((s, i) => ({
      species: SPECIES[i],
      radius: s.radius,
      height: s.height,
      base: s.base,
      trunk: s.trunk,
      leaf: s.leaf,
      bark: s.bark,
    })),
    oaks,
    shrubs: site ? siteShrubs(site) : null,
    broom,
    swath: {
      x0: SWATH.x0,
      x1: SWATH.x1,
      y0: -SWATH.z1,
      y1: -SWATH.z0,
      acres: round(SWATH_ACRES, 4),
    },
    rowSpacing: ROW_SPACING,
    rows,
  };
}
