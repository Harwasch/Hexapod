import * as T from "three";
import type { Sensor } from "../room";
import { viewOf } from "./projector";

export const LIVE_SLOTS = 3;
export const STALE_MS = 2000;
export const FADE_MS = 250;
export const LIVE_NEAR = 0.025;
export const LIVE_FAR = 150;

type Calibration = NonNullable<Sensor["calibration"]>;
export type Source = Pick<Sensor, "calibration" | "lastFrame" | "lastDecoded">;

export function placed(sensor: Sensor, browserAllowed: boolean) {
  if (!sensor.track || sensor.track.isMuted) return false;
  if (sensor.kind === "browser") return browserAllowed && sensor.fixed === true;
  return sensor.kind === "tapo" && sensor.bridge === true;
}

/** Both the sender's clock-corrected capture and a locally presented frame must be fresh. */
export function freshness(now: number, capture?: number, presented?: number) {
  if (capture === undefined || presented === undefined || Math.max(capture, presented) > now)
    return 0;
  return T.MathUtils.clamp((STALE_MS - (now - Math.min(capture, presented))) / FADE_MS, 0, 1);
}

/** Keep incumbents while fresh so a fourth publisher cannot cause cycling. */
export function select<T>(active: Set<T>, ready: T[]) {
  return [...ready.filter((x) => active.has(x)), ...ready.filter((x) => !active.has(x))].slice(
    0,
    LIVE_SLOTS,
  );
}

export function calibrated(cal?: Calibration | null): cal is Calibration {
  return (
    !!cal &&
    (cal.registration ?? "registered") === "registered" &&
    !!cal.resolution &&
    cal.resolution.every((v) => v > 0 && Number.isFinite(v)) &&
    cal.pose.length === 7 &&
    cal.pose.every(Number.isFinite) &&
    Math.hypot(...cal.pose.slice(3)) > 0 &&
    cal.intrinsics.length === 4 &&
    cal.intrinsics.every(Number.isFinite) &&
    (cal.intrinsics[0] ?? 0) > 0 &&
    (cal.intrinsics[1] ?? 0) > 0 &&
    (!cal.distortion || cal.distortion.every(Number.isFinite))
  );
}

export function lens(cal: Calibration) {
  if (!cal.resolution) throw Error("Missing calibration resolution");
  const [width, height] = cal.resolution;
  const [fx, fy, cx, cy] = cal.intrinsics as [number, number, number, number];
  // OpenCV pixel centres start at (0,0). The track may stream at another scale.
  const k = [fx / width, fy / height, (cx + 0.5) / width, (cy + 0.5) / height] as const;
  const [k1 = 0, k2 = 0] = cal.distortion ?? [];
  // Use only the first monotone branch of r(1+k1 r²+k2 r⁴). Otherwise a
  // barrel lens can map distant, out-of-frame rays back onto the image.
  const discriminant = 9 * k1 * k1 - 20 * k2;
  const inverse = discriminant < 0 ? 0 : (Math.sqrt(discriminant) - 3 * k1) / 2;
  const maxR2 = inverse > 0 ? 1 / inverse : 1e10;
  // The depth pass stays rectilinear. Give barrel lenses room beyond the
  // pinhole border, then clip any ray outside the actual depth target.
  const overscan = k1 < 0 || k2 < 0 ? 2 : 1;
  const camera = new T.PerspectiveCamera();
  const { view } = viewOf(cal.pose);
  camera.matrixAutoUpdate = false;
  camera.matrix.copy(view).invert();
  const x = (LIVE_NEAR * overscan) / k[0],
    y = (LIVE_NEAR * overscan) / k[1];
  camera.projectionMatrix.makePerspective(
    -x * k[2],
    x * (1 - k[2]),
    y * k[3],
    -y * (1 - k[3]),
    LIVE_NEAR,
    LIVE_FAR,
  );
  camera.projectionMatrixInverse.copy(camera.projectionMatrix).invert();
  camera.updateMatrixWorld(true);
  return { camera, view, k, radial: new T.Vector4(k1, k2, maxR2, overscan) };
}
