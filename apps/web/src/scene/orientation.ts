import { Quaternion, Vector3 } from "three";

export type Rotation = 0 | 90 | 180 | 270;

/**
 * Clockwise screen rotation that makes a phone's video upright.
 *
 * ARKit (and our pose packets) use the sensor's landscape frame: image x is
 * camera +X, image y is camera -Y. A phone held in portrait sends that
 * landscape buffer, so it arrives on its side. World up, seen in the camera
 * frame, says which image edge is the top. Keep the previous answer when the
 * camera points at the floor or ceiling, or sits between two quadrants.
 */
export function upright(pose: readonly number[], previous: Rotation = 0): Rotation {
  const [x = 0, y = 0, z = 0, w = 1] = pose.slice(3, 7);
  const q = new Quaternion(x, y, z, w);
  if (!Number.isFinite(q.lengthSq()) || q.lengthSq() < 1e-6) return previous;
  const up = new Vector3(0, 1, 0).applyQuaternion(q.normalize().invert());
  if (Math.hypot(up.x, up.y) < 0.5) return previous;
  const angle = (Math.atan2(up.x, up.y) * 180) / Math.PI;
  const snapped = Math.round(angle / 90) * 90;
  if (Math.abs(angle - snapped) > 30) return previous;
  return ((((-snapped % 360) + 360) % 360) as Rotation) || 0;
}

/**
 * The rotation to draw, given the decoded video size. If the sender already
 * rotated its frames (or WebRTC applied orientation metadata), a portrait
 * phone arrives as a portrait video and needs nothing more.
 */
export function display(rotation: Rotation, width: number, height: number): Rotation {
  if (!width || !height) return rotation;
  const portrait = height > width;
  if ((rotation === 90 || rotation === 270) && portrait) return 0;
  return rotation;
}
