import { Quaternion, Vector3 } from "three";

/**
 * Where the live builder says a scanning phone really was (`path.v1`). The phone's own path can
 * come out short, so the surface and photos stand on a corrected one, and everything else drawn
 * at the phone's own pose has to follow, or the camera hangs in front of the wall it films.
 */
export interface Mark {
  sensor: string;
  told: number[];
  centre: number[];
  swing: number[];
  factor: number;
}

const numbers = (v: unknown, n: number): v is number[] =>
  Array.isArray(v) && v.length === n && v.every(Number.isFinite);

export function readMark(text: string): Mark | null {
  const m = JSON.parse(text) as Mark;
  const sound =
    typeof m.sensor === "string" &&
    numbers(m.told, 3) &&
    numbers(m.centre, 3) &&
    numbers(m.swing, 4) &&
    Math.abs(Math.hypot(...m.swing) - 1) < 0.01 &&
    m.factor > 0.5 &&
    m.factor < 2;
  return sound ? m : null;
}

/** A phone's own pose moved onto the corrected path. */
export function onPath(pose: readonly number[], mark: Mark | undefined): number[] {
  if (!mark) return [...pose];
  const swing = new Quaternion().fromArray(mark.swing);
  const at = new Vector3()
    .fromArray(pose)
    .sub(new Vector3().fromArray(mark.told))
    .applyQuaternion(swing)
    .multiplyScalar(mark.factor)
    .add(new Vector3().fromArray(mark.centre));
  const turn = swing.multiply(new Quaternion().fromArray(pose, 3));
  return [...at.toArray(), ...turn.toArray()];
}
