import { consent, guestRecording, recordingHeaders } from "@/account/choices";
/** After Stop: the full recording, and the device's own poses when it had them, go up as
 * one capture of the place, for the finished build. */
import type { components } from "@twin/contracts";

import { putPart } from "@/api/putPart";
import { apiBase } from "@/scene/api";
import { type Access, accessHeaders } from "./access";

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
  access: Access;
  sensorId: string;
  recording: Blob;
  startedAt: number;
  /** Seconds recorded: the file itself may not say (MediaRecorder's webm). */
  duration: number;
  seeds: readonly SeedRow[];
  width: number;
  height: number;
  /** What the phone felt meanwhile (motionlog.ts). */
  motion?: File | null;
  onProgress: (fraction: number) => void;
  signal?: AbortSignal;
}

/** Between two reports of how far a recording's upload is. */
const REPORT_MS = 2000;

type Registered = components["schemas"]["CaptureFileUpload"];
type PartWindow = components["schemas"]["UploadWindow"];
type Recording = components["schemas"]["BrowserRecordingUpload"];

/** The credential for one recording's files. Each answer carries the next one, because one
 * lasts ten minutes and an upload may take longer. */
class Uploader {
  declare organization?: string;
  constructor(
    private token: string,
    private readonly captureId: string,
    private readonly signal: AbortSignal | undefined,
  ) {}

  async file(file: File, onProgress: (uploaded: number) => void) {
    const { file: row, upload } = await this.post<Registered>("/files", {
      filename: file.name,
      contentType: file.type || null,
      bytes: file.size,
    });
    const parts: { partNumber: number; etag: string }[] = [];
    let window: PartWindow = upload;
    for (;;) {
      for (const part of window.parts) {
        const start = (part.partNumber - 1) * window.partSize;
        const blob = file.slice(start, start + window.partSize);
        const etag = await putPart(part.url, blob, {
          signal: this.signal,
          onProgress: (loaded) => onProgress(start + loaded),
        });
        parts.push({ partNumber: part.partNumber, etag });
      }
      if (window.nextPartNumber === null || !window.parts.length) break;
      window = await this.post<PartWindow>(`/files/${row.id}/parts`, {
        firstPartNumber: window.nextPartNumber,
      });
    }
    await this.post(`/files/${row.id}/complete`, { parts });
  }

  /** For the place's step bar on other screens. An upload never waits for it or fails by it. */
  report(confirmedBytes: number, bytesPerSecond: number | null, fraction: number) {
    void fetch(`${apiBase}/captures/${this.captureId}/upload-progress`, {
      method: "POST",
      signal: this.signal ?? null,
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + this.token,
        ...(import.meta.env.VITE_ORGANIZATIONS === "true" && this.organization
          ? { "X-Organization": this.organization }
          : {}),
        ...recordingHeaders(),
      },
      body: JSON.stringify({ confirmedBytes, bytesPerSecond, fraction }),
    }).catch(() => undefined);
  }

  private async post<T>(path: string, body: unknown, retry = true): Promise<T> {
    const response = await fetch(`${apiBase}/captures/${this.captureId}${path}`, {
      method: "POST",
      signal: this.signal ?? null,
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + this.token,
        ...(import.meta.env.VITE_ORGANIZATIONS === "true" && this.organization
          ? { "X-Organization": this.organization }
          : {}),
        ...recordingHeaders(),
      },
      body: JSON.stringify(body),
    });
    this.token = response.headers.get("x-handoff-token") ?? this.token;
    const delay = response.headers.get("Retry-After");
    if (
      retry &&
      response.status === 503 &&
      delay &&
      /^\d+$/.test(delay) &&
      Number(delay) <= 60 &&
      path.endsWith("/complete") &&
      ["test", "live"].includes(String(import.meta.env.VITE_BILLING))
    ) {
      await new Promise<void>((resolve) => setTimeout(resolve, Number(delay) * 1000));
      this.signal?.throwIfAborted();
      return this.post<T>(path, body, false);
    }
    if (!response.ok) throw Error(`Upload refused (${String(response.status)})`);
    return (await response.json()) as T;
  }
}

export async function uploadRecording(u: Upload): Promise<void> {
  if (u.access.key) await guestRecording();
  else await consent("recording");
  const place = encodeURIComponent(u.access.placeId);
  const headers =
    import.meta.env.VITE_ORGANIZATIONS === "true" ? accessHeaders(u.access) : undefined;
  const response = await fetch(
    `${apiBase}/places/${place}/browser-camera/${u.sensorId}/recordings`,
    {
      method: "POST",
      signal: u.signal ?? null,
      headers: {
        "Content-Type": "application/json",
        ...(headers ?? accessHeaders(u.access)),
        ...recordingHeaders(),
      },
      body: JSON.stringify({
        startedAt: new Date(u.startedAt).toISOString(),
        durationS: u.duration,
      }),
    },
  );
  if (!response.ok) throw Error(`Recording refused (${String(response.status)})`);
  const { captureId, token } = (await response.json()) as Recording;
  // The recording goes last: the build starts when it lands, and needs the poses there.
  const files = [
    ...(u.seeds.length ? [seedFile(u.seeds, u.width, u.height)] : []),
    ...(u.motion ? [u.motion] : []),
    new File([u.recording], recordingName(u.recording.type), { type: u.recording.type }),
  ];
  const total = files.reduce((sum, f) => sum + f.size, 0) || 1;
  const uploader = new Uploader(token, captureId, u.signal);
  if (headers) uploader.organization = headers["X-Organization"] ?? "";
  let done = 0;
  for (const file of files) {
    const began = performance.now();
    let last = began - REPORT_MS;
    await uploader.file(file, (n) => {
      u.onProgress(Math.min(1, (done + n) / total));
      const now = performance.now();
      // The poses are a moment; the recording is what a person waits for.
      if (file !== files.at(-1) || now - last < REPORT_MS) return;
      last = now;
      const seconds = (now - began) / 1000;
      uploader.report(n, seconds >= 1 ? n / seconds : null, Math.min(1, n / (file.size || 1)));
    });
    done += file.size;
  }
  u.onProgress(1);
}
