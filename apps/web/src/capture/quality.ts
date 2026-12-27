/** How well this device can scan: what it offers, as 1 to 4 bars.
 *
 * Position and depth are what an iPhone's LiDAR gives the live builder for free. A
 * browser gets them from WebXR on Android Chrome, otherwise they are worked out from
 * the video on a server, which is slower and less exact. Motion sensors give gravity
 * and a turn rate, which steady that estimate. Resolution caps the photo detail.
 */
export interface Capabilities {
  /** WebXR immersive-ar with camera access: metric position from the device. */
  position: boolean;
  /** WebXR depth sensing. */
  depth: boolean;
  /** DeviceMotion events (gravity, turn rate). */
  motion: boolean;
  /** Camera frame size, longer side, in pixels (0 before the camera starts). */
  pixels: number;
  /** Frames a second the camera actually delivers (0 before it starts). */
  fps: number;
}

export type Need = "position" | "depth" | "motion" | "pixels" | "fps";

export function bars(c: Capabilities): 1 | 2 | 3 | 4 {
  if (c.position && c.depth && c.pixels >= 1280) return 4;
  if (c.position) return 3;
  if (c.motion && c.pixels >= 1280 && c.fps >= 20) return 2;
  return 1;
}

/** What is missing, most important first. */
export function missing(c: Capabilities): Need[] {
  const out: Need[] = [];
  if (!c.position) out.push("position");
  if (!c.depth) out.push("depth");
  if (!c.motion) out.push("motion");
  if (c.pixels && c.pixels < 1280) out.push("pixels");
  if (c.fps && c.fps < 20) out.push("fps");
  return out;
}
