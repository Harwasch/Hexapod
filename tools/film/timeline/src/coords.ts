/**
 * Engine (three.js, Y-up) to Blender (Z-up): blender = (x, -z, y). The map is a proper
 * rotation (+90 degrees about x), so a rotation about an engine axis is the same angle about
 * the mapped axis: the engine's heading about +y is Blender's heading about +z.
 */
export type Vec3 = readonly [number, number, number];
/** Quaternion, Blender's order: w, x, y, z. */
export type Quat = readonly [number, number, number, number];

export const toBlender = (x: number, y: number, z: number): Vec3 => [x, -z, y];
export const fromBlender = (x: number, y: number, z: number): Vec3 => [x, z, -y];

/** An engine quaternion (three.js x, y, z, w) as a Blender one (w, x, y, z). */
export const quatToBlender = (x: number, y: number, z: number, w: number): Quat => [w, x, -z, y];

/** Fixed decimals, so the JSON is the same bytes on any machine; never "-0". */
export function round(v: number, places = 4): number {
  const k = 10 ** places;
  const r = Math.round(v * k) / k;
  return r === 0 ? 0 : r;
}

export const roundVec = (v: readonly number[], places = 4): number[] =>
  v.map((c) => round(c, places));
