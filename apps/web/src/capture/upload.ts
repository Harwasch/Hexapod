/** After Stop: the full recording, and the device's own poses when it had them, go up as
 * one capture of the place, for the finished build. */
import type { Capture } from "@twin/contracts";

import { api, unwrap } from "@/api/client";
import { uploadCaptureFile } from "@/api/uploads";

/** One camera the device measured (WebXR): seconds into the recording, camera to place
 * (row-major 4x4, metres, OpenGL axes: y up, looking down -z), normalized intrinsics. */
export interface SeedRow {
  t: number;
  c2w: number[];
  k: number[];
}

export const SEED_FORMAT = "worldops-seed-poses-v1";

/** Translation xyz + unit quaternion xyzw as a row-major 4x4. */
export function matrix(pose: readonly number[]): number[] {
  const [tx = 0, ty = 0, tz = 0, x = 0, y = 0, z = 0, w = 1] = pose;
  return [
    1 - 2 * (y * y + z * z),
    2 * (x * y - z * w),
    2 * (x * z + y * w),
    tx,
    2 * (x * y + z * w),
    1 - 2 * (x * x + z * z),
    2 * (y * z - x * w),
    ty,
    2 * (x * z - y * w),
    2 * (y * z + x * w),
    1 - 2 * (x * x + y * y),
    tz,
    0,
    0,
    0,
    1,
  ];
}

export function seedFile(rows: readonly SeedRow[], width: number, height: number): File {
  const body = { format: SEED_FORMAT, axes: "opengl", width, height, rows };
  return new File([JSON.stringify(body)], "seed-poses.json", { type: "application/json" });
}

export function recordingName(type: string) {
  return "recording." + (type.includes("mp4") ? "mp4" : "webm");
}

export interface Upload {
  placeId: string;
  sensorId: string;
  recording: Blob;
  startedAt: number;
  /** Seconds recorded: the file itself may not say (MediaRecorder's webm). */
  duration: number;
  seeds: readonly SeedRow[];
  width: number;
  height: number;
  onProgress: (fraction: number) => void;
  signal?: AbortSignal;
}

export async function uploadRecording(u: Upload): Promise<Capture> {
  const capture = await unwrap<Capture>(
    api.POST("/api/v1/captures", {
      body: {
        name: "Browser camera",
        kind: "video",
        sensor: "browser",
        capturedAt: new Date(u.startedAt).toISOString(),
        metadata: {
          origin: "browser-camera",
          sceneId: u.placeId,
          sensorId: u.sensorId,
          durationS: u.duration,
        },
      },
    }),
  );
  // The recording goes last: the build starts when it lands, and needs the poses there.
  const files = [
    ...(u.seeds.length ? [seedFile(u.seeds, u.width, u.height)] : []),
    new File([u.recording], recordingName(u.recording.type), { type: u.recording.type }),
  ];
  const total = files.reduce((sum, f) => sum + f.size, 0) || 1;
  let done = 0;
  for (const file of files) {
    await uploadCaptureFile({
      captureId: capture.id,
      file,
      signal: u.signal,
      onProgress: (p) => u.onProgress(Math.min(1, (done + p.uploaded) / total)),
    });
    done += file.size;
  }
  u.onProgress(1);
  return capture;
}
